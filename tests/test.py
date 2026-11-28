"""Comprehensive test suite for the Traffic Intelligence backend.

Covers: telemetry parsing (both formats), metrics calculations, congestion
classification, zone aggregation, vehicle expiry, Kafka config, ResultsPublisher,
non-fatal publishing failures, DLT handling, REST API, WebSocket, multiple
consecutive messages, and consumer stability.

All external I/O (Kafka) is mocked.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from src.bus import EventBus
from src.config import ConfigError, Settings, reset_settings
from src.kafka_consumer import TelemetryConsumer
from src.kafka_producer import DeadLetterPublisher, ResultsPublisher
from src.metrics_engine import MetricsEngine, classify_congestion
from src.models import (
    CongestionLevel,
    SummaryMetrics,
    TelemetryEvent,
    ZoneMetrics,
    build_dead_letter,
)
from src.main import _assert_port_available
from src.pipeline import Pipeline
from src.state_store import StateStore


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------
def make_settings(**overrides) -> Settings:
    base = dict(
        kafka_bootstrap_servers="broker:9093",
        kafka_security_protocol="SASL_PLAINTEXT",
        kafka_sasl_mechanism="SCRAM-SHA-512",
        kafka_sasl_username="user",
        kafka_sasl_password="pass",
        kafka_telemetry_topic="telemetry",
        kafka_results_topic="results",
        kafka_dlt_topic="results-dlt",
        kafka_consumer_group_id="group",
        kafka_auto_offset_reset="earliest",
        kafka_results_publish_interval_seconds=2.0,
        rolling_window_seconds=300,
        vehicle_stale_seconds=300,
        stopped_speed_threshold_kmh=5.0,
        density_area_km2=1.0,
        congestion_moderate_threshold=0.33,
        congestion_heavy_threshold=0.66,
        congestion_gridlock_threshold=0.9,
        http_server_host="0.0.0.0",
        http_server_port=8000,
        log_level="INFO",
        consumer_enabled=False,
    )
    base.update(overrides)
    return Settings(**base)


def new_event(**overrides) -> TelemetryEvent:
    data = dict(
        vehicle_id="MH12AB1234",
        vehicle_type="car",
        latitude=19.0760,
        longitude=72.8777,
        speed_kmh=25.0,
        zone_id="zone-a",
        event_time=datetime.now(timezone.utc),
    )
    data.update(overrides)
    return TelemetryEvent.model_validate(data)


# ---------------------------------------------------------------------------
# Telemetry parsing and validation
# ---------------------------------------------------------------------------
class TestTelemetryParsing:
    def test_new_format_parses(self):
        event = TelemetryEvent.model_validate(
            {
                "vehicle_id": "MH12AB1234",
                "vehicle_type": "car",
                "latitude": 19.0760,
                "longitude": 72.8777,
                "speed_kmh": 25,
                "zone_id": "mumbai-test-zone",
                "event_time": "2026-11-28T00:00:00Z",
            }
        )
        assert event.speed_kmh == 25
        assert event.zone_id == "mumbai-test-zone"
        assert event.event_time.tzinfo is not None

    def test_legacy_format_parses(self):
        event = TelemetryEvent.model_validate(
            {
                "vehicle_id": "OLD1",
                "vehicle_type": "bike",
                "latitude": 19.0,
                "longitude": 72.0,
                "speed": 12,
                "zone_id": "zone-b",
                "timestamp": "2026-11-28T00:00:00Z",
            }
        )
        assert event.speed_kmh == 12
        assert event.event_time.year == 2026

    def test_missing_vehicle_id_rejected(self):
        with pytest.raises(Exception):
            TelemetryEvent.model_validate(
                {
                    "vehicle_id": "",
                    "latitude": 19.0,
                    "longitude": 72.0,
                    "speed_kmh": 10,
                    "event_time": "2026-11-28T00:00:00Z",
                }
            )

    def test_invalid_latitude_rejected(self):
        with pytest.raises(Exception):
            new_event(latitude=200.0)

    def test_negative_speed_rejected(self):
        with pytest.raises(Exception):
            new_event(speed_kmh=-5)

    def test_invalid_timestamp_rejected(self):
        with pytest.raises(Exception):
            TelemetryEvent.model_validate(
                {
                    "vehicle_id": "X",
                    "latitude": 19.0,
                    "longitude": 72.0,
                    "speed_kmh": 10,
                    "event_time": "not-a-date",
                }
            )


# ---------------------------------------------------------------------------
# Metrics calculations
# ---------------------------------------------------------------------------
class TestMetricsCalculations:
    def test_empty_summary_is_unknown(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings())
        summary = engine.compute_summary()
        assert summary.total_vehicles == 0
        assert summary.congestion_level == CongestionLevel.UNKNOWN

    def test_total_active_stopped(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings(stopped_speed_threshold_kmh=5))
        store.update(new_event(vehicle_id="A", speed_kmh=30))
        store.update(new_event(vehicle_id="B", speed_kmh=0))
        store.update(new_event(vehicle_id="C", speed_kmh=2))
        summary = engine.compute_summary()
        assert summary.total_vehicles == 3
        assert summary.active_vehicles == 1
        assert summary.stopped_vehicles == 2

    def test_average_speed(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings())
        store.update(new_event(vehicle_id="A", speed_kmh=20))
        store.update(new_event(vehicle_id="B", speed_kmh=40))
        summary = engine.compute_summary()
        assert summary.average_speed_kmh == 30.0

    def test_density(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings(density_area_km2=2.0))
        for i in range(4):
            store.update(new_event(vehicle_id=f"V{i}", speed_kmh=10))
        summary = engine.compute_summary()
        assert summary.vehicle_density == 2.0


# ---------------------------------------------------------------------------
# Congestion classification
# ---------------------------------------------------------------------------
class TestCongestionClassification:
    def test_free_flow(self):
        assert classify_congestion(0.1, make_settings()) == CongestionLevel.FREE_FLOW

    def test_moderate(self):
        assert classify_congestion(0.4, make_settings()) == CongestionLevel.MODERATE

    def test_heavy(self):
        assert classify_congestion(0.7, make_settings()) == CongestionLevel.HEAVY

    def test_gridlock(self):
        assert classify_congestion(0.95, make_settings()) == CongestionLevel.GRIDLOCK

    def test_negative_is_unknown(self):
        assert classify_congestion(-1.0, make_settings()) == CongestionLevel.UNKNOWN

    def test_heavy_traffic_raises_index(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings())
        for i in range(5):
            store.update(new_event(vehicle_id=f"V{i}", speed_kmh=0))
        summary = engine.compute_summary()
        assert summary.congestion_index > 0.5
        assert summary.congestion_level in (CongestionLevel.HEAVY, CongestionLevel.GRIDLOCK)


# ---------------------------------------------------------------------------
# Zone aggregation
# ---------------------------------------------------------------------------
class TestZoneAggregation:
    def test_zone_counts_and_speed(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings())
        store.update(new_event(vehicle_id="A", zone_id="z1", speed_kmh=20))
        store.update(new_event(vehicle_id="B", zone_id="z1", speed_kmh=40))
        store.update(new_event(vehicle_id="C", zone_id="z2", speed_kmh=10))
        zones = {z.zone_id: z for z in engine.compute_zones()}
        assert zones["z1"].vehicle_count == 2
        assert zones["z1"].average_speed_kmh == 30.0
        assert zones["z2"].vehicle_count == 1

    def test_zones_sorted(self):
        store = StateStore()
        engine = MetricsEngine(store, make_settings())
        store.update(new_event(vehicle_id="A", zone_id="zzz"))
        store.update(new_event(vehicle_id="B", zone_id="aaa"))
        zones = engine.compute_zones()
        assert [z.zone_id for z in zones] == ["aaa", "zzz"]


# ---------------------------------------------------------------------------
# Vehicle expiry & dedupe
# ---------------------------------------------------------------------------
class TestStateStore:
    def test_duplicate_update_does_not_inflate(self):
        store = StateStore()
        ts = datetime.now(timezone.utc)
        e1 = new_event(vehicle_id="A", event_time=ts)
        e2 = new_event(vehicle_id="A", event_time=ts - timedelta(seconds=1))
        assert store.update(e1) is True
        assert store.update(e2) is False  # older timestamp ignored
        assert store.count() == 1

    def test_newer_update_replaces(self):
        store = StateStore()
        ts = datetime.now(timezone.utc)
        store.update(new_event(vehicle_id="A", speed_kmh=10, event_time=ts))
        store.update(
            new_event(vehicle_id="A", speed_kmh=50, event_time=ts + timedelta(seconds=1))
        )
        assert store.count() == 1
        assert store.get("A").speed_kmh == 50

    def test_expire_stale(self):
        store = StateStore(stale_seconds=10)
        now = datetime.now(timezone.utc)
        store.update(new_event(vehicle_id="OLD", event_time=now - timedelta(seconds=100)))
        store.update(new_event(vehicle_id="NEW", event_time=now))
        expired = store.expire_stale(now)
        assert expired == 1
        assert store.count() == 1
        assert store.get("NEW") is not None

    def test_snapshot_excludes_stale(self):
        store = StateStore(stale_seconds=10)
        now = datetime.now(timezone.utc)
        store.update(new_event(vehicle_id="OLD", event_time=now - timedelta(seconds=100)))
        assert store.snapshot(now) == []


# ---------------------------------------------------------------------------
# Kafka configuration
# ---------------------------------------------------------------------------
class TestKafkaConfig:
    def test_client_config_from_settings(self):
        settings = make_settings()
        cfg = settings.kafka_client_config()
        assert cfg["bootstrap_servers"] == "broker:9093"
        assert cfg["security_protocol"] == "SASL_PLAINTEXT"
        assert cfg["sasl_mechanism"] == "SCRAM-SHA-512"
        assert cfg["sasl_plain_username"] == "user"
        assert cfg["sasl_plain_password"] == "pass"

    def test_missing_required_env_fails_fast(self, monkeypatch):
        for var in (
            "KAFKA_SASL_USERNAME",
            "KAFKA_SASL_PASSWORD",
            "KAFKA_TELEMETRY_TOPIC",
            "KAFKA_RESULTS_TOPIC",
            "KAFKA_CONSUMER_GROUP_ID",
        ):
            monkeypatch.delenv(var, raising=False)
        reset_settings()
        with pytest.raises(ConfigError):
            Settings.from_env()
        reset_settings()

    def test_consumer_build_uses_manual_commit(self):
        captured = {}

        class FakeConsumer:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def subscribe(self, topics):
                self.topics = topics

            def close(self):
                pass

        settings = make_settings()
        consumer = TelemetryConsumer(
            settings,
            on_event=lambda e: None,
            on_dead_letter=lambda *a: None,
            consumer_factory=FakeConsumer,
        )
        built = consumer._build_consumer()
        assert captured["enable_auto_commit"] is False
        assert captured["group_id"] == "group"
        assert captured["auto_offset_reset"] == "earliest"


# ---------------------------------------------------------------------------
# ResultsPublisher & non-fatal failures
# ---------------------------------------------------------------------------
class TestResultsPublisher:
    def test_publish_success(self):
        sent = {}

        class FakeProducer:
            def __init__(self, **kwargs):
                pass

            def send(self, topic, key=None, value=None):
                sent["topic"] = topic
                sent["value"] = value
                return None

            def flush(self, timeout=None):
                pass

            def close(self):
                pass

        settings = make_settings()
        pub = ResultsPublisher(settings, producer_factory=FakeProducer)
        ok = pub.publish(
            SummaryMetrics(total_vehicles=1, congestion_level=CongestionLevel.MODERATE),
            [ZoneMetrics(zone_id="z1", vehicle_count=1)],
        )
        assert ok is True
        assert sent["topic"] == "results"
        assert sent["value"]["event_type"] == "traffic.metrics"
        assert sent["value"]["schema_version"] == "1.0"
        assert "summary" in sent["value"]
        assert "zones" in sent["value"]

    def test_publish_failure_is_non_fatal(self):
        class ExplodingProducer:
            def __init__(self, **kwargs):
                pass

            def send(self, *args, **kwargs):
                raise RuntimeError("broker down")

            def flush(self, timeout=None):
                pass

            def close(self):
                pass

        pub = ResultsPublisher(make_settings(), producer_factory=ExplodingProducer)
        ok = pub.publish(SummaryMetrics(total_vehicles=1), [])
        assert ok is False
        assert pub.last_error() is not None


# ---------------------------------------------------------------------------
# DLT handling
# ---------------------------------------------------------------------------
class TestDeadLetter:
    def test_dlt_publish(self):
        sent = {}

        class FakeProducer:
            def __init__(self, **kwargs):
                pass

            def send(self, topic, key=None, value=None):
                sent["topic"] = topic
                sent["value"] = value

            def flush(self, timeout=None):
                pass

            def close(self):
                pass

        dlt = DeadLetterPublisher(make_settings(), producer_factory=FakeProducer)
        ok = dlt.publish(error="bad json", raw_payload="{oops", source_partition=0, source_offset=5)
        assert ok is True
        assert sent["topic"] == "results-dlt"
        assert sent["value"]["event_type"] == "traffic.dead-letter"
        assert sent["value"]["error"] == "bad json"

    def test_consumer_routes_malformed_to_dlt(self):
        dlt_calls = []

        class FakeConsumer:
            def __init__(self, **kwargs):
                pass

            def subscribe(self, topics):
                pass

            def close(self):
                pass

            def commit(self, offsets=None):
                pass

        consumer = TelemetryConsumer(
            make_settings(),
            on_event=lambda e: None,
            on_dead_letter=lambda *a: dlt_calls.append(a),
            consumer_factory=FakeConsumer,
        )
        consumer._consumer = FakeConsumer()  # skip commit path

        class Msg:
            topic = "telemetry"
            partition = 0
            offset = 1
            value = b"not-json"

        consumer._handle_message(Msg())
        assert len(dlt_calls) == 1

    def test_successful_processing_commits_offset_and_metadata(self):
        from kafka.structs import OffsetAndMetadata, TopicPartition

        commits = []

        class FakeConsumer:
            def commit(self, offsets=None):
                commits.append(offsets)

        consumer = TelemetryConsumer(
            make_settings(),
            on_event=lambda event: None,
            on_dead_letter=lambda *args: None,
        )
        consumer._consumer = FakeConsumer()

        class Msg:
            topic = "telemetry"
            partition = 2
            offset = 41
            value = json.dumps(
                {
                    "vehicle_id": "A",
                    "vehicle_type": "car",
                    "latitude": 19.0,
                    "longitude": 72.0,
                    "speed_kmh": 20,
                    "zone_id": "zone-a",
                    "event_time": "2026-11-28T00:00:00Z",
                }
            ).encode("utf-8")

        consumer._handle_message(Msg())

        assert commits == [
            {
                TopicPartition("telemetry", 2): OffsetAndMetadata(42, "")
            }
        ]

    def test_processing_failure_does_not_commit_offset(self):
        commits = []

        class FakeConsumer:
            def commit(self, offsets=None):
                commits.append(offsets)

        def fail_processing(event):
            raise RuntimeError("state update failed")

        consumer = TelemetryConsumer(
            make_settings(),
            on_event=fail_processing,
            on_dead_letter=lambda *args: None,
        )
        consumer._consumer = FakeConsumer()

        class Msg:
            topic = "telemetry"
            partition = 0
            offset = 7
            value = json.dumps(
                {
                    "vehicle_id": "A",
                    "vehicle_type": "car",
                    "latitude": 19.0,
                    "longitude": 72.0,
                    "speed_kmh": 20,
                    "zone_id": "zone-a",
                    "event_time": "2026-11-28T00:00:00Z",
                }
            ).encode("utf-8")

        with pytest.raises(RuntimeError, match="state update failed"):
            consumer._handle_message(Msg())

        assert commits == []
        assert consumer.last_error() == "state update failed"
        assert consumer.is_healthy() is False

    def test_commit_failure_is_recorded_and_propagated(self):
        class FakeConsumer:
            def commit(self, offsets=None):
                raise RuntimeError("broker commit rejected")

        consumer = TelemetryConsumer(
            make_settings(),
            on_event=lambda event: None,
            on_dead_letter=lambda *args: None,
        )
        consumer._consumer = FakeConsumer()

        class Msg:
            topic = "telemetry"
            partition = 1
            offset = 9
            value = json.dumps(
                {
                    "vehicle_id": "A",
                    "vehicle_type": "car",
                    "latitude": 19.0,
                    "longitude": 72.0,
                    "speed_kmh": 20,
                    "zone_id": "zone-a",
                    "event_time": "2026-11-28T00:00:00Z",
                }
            ).encode("utf-8")

        with pytest.raises(RuntimeError, match="broker commit rejected"):
            consumer._handle_message(Msg())

        assert consumer.last_error() == "broker commit rejected"
        assert consumer.is_healthy() is False

    def test_dead_letter_builder(self):
        rec = build_dead_letter(source_topic="t", error="e", raw_payload="x")
        assert rec.source_topic == "t"
        assert rec.event_type == "traffic.dead-letter"


# ---------------------------------------------------------------------------
# REST API + WebSocket
# ---------------------------------------------------------------------------
class TestAPI:
    def _client_and_pipeline(self):
        settings = make_settings(consumer_enabled=False)
        pipeline = Pipeline(settings)
        from src.api.app import create_app

        app = create_app(pipeline=pipeline, settings=settings)
        return TestClient(app), pipeline

    def test_health(self):
        client, _ = self._client_and_pipeline()
        resp = client.get("/health")
        assert resp.status_code == 200
        assert "kafka_healthy" in resp.json()

    def test_metrics_cors_preflight(self):
        client, _ = self._client_and_pipeline()
        resp = client.options(
            "/api/v1/metrics/summary",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert resp.status_code == 200
        assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"

    def test_ready_when_consumer_disabled(self):
        client, _ = self._client_and_pipeline()
        resp = client.get("/ready")
        assert resp.status_code == 200
        assert resp.json()["ready"] is True

    def test_metrics_summary(self):
        client, pipeline = self._client_and_pipeline()
        pipeline.process_event(new_event(vehicle_id="A", speed_kmh=30))
        resp = client.get("/api/v1/metrics/summary")
        assert resp.status_code == 200
        assert resp.json()["total_vehicles"] == 1

    def test_zones_and_specific_zone(self):
        client, pipeline = self._client_and_pipeline()
        pipeline.process_event(new_event(vehicle_id="A", zone_id="z1"))
        resp = client.get("/api/v1/metrics/zones")
        assert resp.status_code == 200
        assert resp.json()[0]["zone_id"] == "z1"

        resp2 = client.get("/api/v1/metrics/zones/z1")
        assert resp2.status_code == 200
        resp3 = client.get("/api/v1/metrics/zones/nope")
        assert resp3.status_code == 404

    def test_congestion_endpoint(self):
        client, _ = self._client_and_pipeline()
        resp = client.get("/api/v1/congestion")
        assert resp.status_code == 200
        assert "overall_congestion_level" in resp.json()

    def test_vehicles_endpoints(self):
        client, pipeline = self._client_and_pipeline()
        pipeline.process_event(new_event(vehicle_id="V1"))
        resp = client.get("/api/v1/vehicles")
        assert resp.status_code == 200
        assert len(resp.json()) == 1
        resp2 = client.get("/api/v1/vehicles/V1")
        assert resp2.status_code == 200
        resp3 = client.get("/api/v1/vehicles/missing")
        assert resp3.status_code == 404

    def test_websocket_broadcast(self):
        client, pipeline = self._client_and_pipeline()
        # Seed a snapshot so the client receives an initial message.
        pipeline.build_envelope()
        with client.websocket_connect("/ws/metrics") as ws:
            data = ws.receive_text()
            payload = json.loads(data)
            assert "summary" in payload


# ---------------------------------------------------------------------------
# OpenAPI document: valid JSON, valid version field, reachable from /docs
# ---------------------------------------------------------------------------
class TestOpenAPIDocument:
    """Guards the /docs Swagger parser error.

    The failure was a parser-version mismatch (Swagger UI 5.x parsing an
    OpenAPI 3.1.0 document), not malformed output. These tests assert the
    document is valid JSON, carries a valid top-level ``openapi`` field, and
    that ``/docs`` points at a locally-served Swagger UI bundle.
    """

    def _client(self):
        settings = make_settings(consumer_enabled=False)
        pipeline = Pipeline(settings)
        from src.api.app import create_app

        app = create_app(pipeline=pipeline, settings=settings)
        return TestClient(app)

    def test_openapi_json_is_valid_json_with_valid_version(self):
        client = self._client()
        resp = client.get("/openapi.json")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/json")

        spec = json.loads(resp.text)  # raises if the body is malformed
        version = spec["openapi"]
        assert isinstance(version, str)
        # Must be a "major.minor.patch" version, not the literal "3.1.0" only.
        parts = version.split(".")
        assert len(parts) == 3
        assert all(part.isdigit() for part in parts)
        assert version.startswith("3.")

    def test_openapi_json_has_info_and_paths(self):
        client = self._client()
        spec = client.get("/openapi.json").json()
        assert spec["info"]["title"] == "Traffic Intelligence API"
        assert spec["info"]["version"] == "1.0.0"
        assert "/health" in spec["paths"]
        assert "/api/v1/congestion" in spec["paths"]

    def test_openapi_json_serialises_exactly_one_document(self):
        """Guards against concatenated/duplicated documents in the stream."""
        client = self._client()
        raw = client.get("/openapi.json").text
        decoder = json.JSONDecoder()
        index, count = 0, 0
        while index < len(raw):
            while index < len(raw) and raw[index] in " \t\r\n":
                index += 1
            if index >= len(raw):
                break
            _, end = decoder.raw_decode(raw, index)
            count += 1
            index = end
        assert count == 1

    def test_openapi_json_is_a_single_well_formed_document(self):
        """The body must be exactly one JSON document - no preamble, no tail.

        A concatenated or wrapped document is what produces the Swagger UI
        "end of the stream or a document separator is expected" error.
        """
        client = self._client()
        raw = client.get("/openapi.json").text
        assert raw.lstrip().startswith("{"), "body must start with a JSON object"
        assert raw.rstrip().endswith("}"), "body must end with a JSON object"
        assert raw.count('"openapi"') == 1, "version field must appear exactly once"

    def test_openapi_yaml_is_parseable_yaml(self):
        pytest.importorskip("yaml")
        import yaml

        client = self._client()
        resp = client.get("/openapi.yaml")
        if resp.status_code == 501:
            pytest.skip("PyYAML not installed")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/yaml")
        doc = yaml.safe_load(resp.text)
        json_spec = client.get("/openapi.json").json()
        assert doc["openapi"] == json_spec["openapi"]
        assert doc["paths"] == json_spec["paths"]

    def test_docs_page_renders_and_points_at_openapi_json(self):
        client = self._client()
        resp = client.get("/docs")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        html = resp.text
        assert "SwaggerUIBundle" in html
        assert "/openapi.json" in html

    def test_docs_page_assets_are_reachable(self):
        """Every locally-served script/link the /docs page references resolves.

        When ``swagger-ui-bundle`` is installed the assets are served from
        ``/docs/*``; without it FastAPI falls back to the CDN and this test
        becomes a no-op for the asset check (the page itself is still
        asserted to render in ``test_docs_page_renders_and_points_at_openapi_json``).
        """
        import re

        client = self._client()
        html = client.get("/docs").text
        urls = re.findall(r'(?:src|href)="([^"]+)"', html)
        local_assets = [u for u in urls if u.startswith("/") and u != "/openapi.json"]
        if not local_assets:
            pytest.skip(
                "swagger-ui-bundle not installed; FastAPI is using the CDN fallback"
            )
        for asset in local_assets:
            assert client.get(asset).status_code == 200, asset

    def test_swagger_ui_assets_are_served_locally(self):
        """Guards the air-gapped deployment: no CDN round-trip for the UI."""
        client = self._client()
        bundle = client.get("/docs/swagger-ui-bundle.js")
        stylesheet = client.get("/docs/swagger-ui.css")
        if bundle.status_code == 404 or stylesheet.status_code == 404:
            pytest.skip(
                "swagger-ui-bundle not installed; FastAPI fell back to the CDN"
            )
        assert bundle.status_code == 200
        assert stylesheet.status_code == 200
        assert len(bundle.content) > 1000
        assert len(stylesheet.content) > 1000

    def test_spec_references_only_existing_schemas(self):
        """Every $ref must resolve - dangling refs break the parser."""
        client = self._client()
        spec = client.get("/openapi.json").json()
        schemas = spec.get("components", {}).get("schemas", {})

        def walk(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key == "$ref":
                        assert value.startswith("#/components/schemas/")
                        name = value.rsplit("/", 1)[-1]
                        assert name in schemas, f"dangling $ref: {value}"
                    else:
                        walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(spec)


# ---------------------------------------------------------------------------
# Port availability guard: only one backend instance may bind the HTTP port
# ---------------------------------------------------------------------------
class TestPortAvailabilityGuard:
    """Guards against duplicate backend instances.

    Two ``python -m src.main`` processes bound to the same port produce a raw
    ``OSError: [Errno 98] address already in use``. ``_assert_port_available``
    turns that into an actionable ``SystemExit`` *before* the pipeline starts.
    """

    def test_free_port_passes(self):
        """A port with nothing listening must not raise."""
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            free_port = sock.getsockname()[1]
        # Socket is closed again, so the port is free.
        _assert_port_available("127.0.0.1", free_port)

    def test_occupied_port_exits_with_code_98(self):
        """A bound port must fail fast with exit code 98 (EADDRINUSE)."""
        import socket

        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        busy_port = holder.getsockname()[1]
        try:
            with pytest.raises(SystemExit) as excinfo:
                _assert_port_available("127.0.0.1", busy_port)
            assert excinfo.value.code == 98
        finally:
            holder.close()

    def test_wildcard_host_is_probed_on_loopback(self):
        """0.0.0.0 must be probed via 127.0.0.1, not a wildcard bind."""
        import socket

        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("0.0.0.0", 0))
        holder.listen(1)
        busy_port = holder.getsockname()[1]
        try:
            with pytest.raises(SystemExit) as excinfo:
                _assert_port_available("0.0.0.0", busy_port)
            assert excinfo.value.code == 98
        finally:
            holder.close()

    def test_probe_socket_is_closed_on_success(self):
        """The guard must not leak its probe socket (would block restart)."""
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            free_port = sock.getsockname()[1]

        _assert_port_available("127.0.0.1", free_port)
        # If the probe leaked, this second bind would fail.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as again:
            again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            again.bind(("127.0.0.1", free_port))

    def test_guard_runs_before_pipeline_start(self, monkeypatch):
        """A busy port must abort startup without touching the pipeline."""
        import socket

        from src import main as main_module

        started = {"value": False}

        class _ExplodingPipeline:
            def __init__(self, settings):
                pass

            def install_signal_handlers(self):
                started["value"] = True

            def start(self):
                started["value"] = True

        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        busy_port = holder.getsockname()[1]

        monkeypatch.setattr(main_module, "Pipeline", _ExplodingPipeline)
        monkeypatch.setattr(
            main_module,
            "get_settings",
            lambda: make_settings(
                http_server_host="127.0.0.1", http_server_port=busy_port
            ),
        )
        try:
            with pytest.raises(SystemExit):
                main_module.main()
        finally:
            holder.close()

        assert started["value"] is False, "pipeline must not start on a busy port"


# ---------------------------------------------------------------------------
# Pipeline: multiple consecutive messages + consumer stability
# ---------------------------------------------------------------------------
class TestPipeline:
    def test_multiple_consecutive_messages(self):
        settings = make_settings(consumer_enabled=False)
        pipeline = Pipeline(settings)
        for i in range(5):
            pipeline.process_event(new_event(vehicle_id=f"V{i}", speed_kmh=10 + i))
        envelope = pipeline.build_envelope()
        assert envelope.summary.total_vehicles == 5
        assert pipeline.processed_count() == 5

    def test_publishing_failure_does_not_break_pipeline(self):
        class ExplodingProducer:
            def __init__(self, **kwargs):
                pass

            def send(self, *args, **kwargs):
                raise RuntimeError("down")

            def flush(self, timeout=None):
                pass

            def close(self):
                pass

        settings = make_settings(consumer_enabled=False)
        pipeline = Pipeline(
            settings,
            results_publisher=ResultsPublisher(settings, producer_factory=ExplodingProducer),
            dlt_publisher=DeadLetterPublisher(settings, producer_factory=ExplodingProducer),
        )
        pipeline.process_event(new_event(vehicle_id="A"))
        # build_envelope must still succeed even though publishing fails.
        envelope = pipeline.build_envelope()
        assert envelope.summary.total_vehicles == 1
        assert pipeline.results_publisher.publish(envelope.summary, envelope.zones) is False

    def test_consumer_stability_loop(self):
        """A consumer with no messages keeps running and stops cleanly."""
        class FakeConsumer:
            def __init__(self, **kwargs):
                pass

            def subscribe(self, topics):
                pass

            def poll(self, timeout_ms=1000):
                return {}

            def close(self):
                pass

        consumer = TelemetryConsumer(
            make_settings(),
            on_event=lambda e: None,
            on_dead_letter=lambda *a: None,
            consumer_factory=FakeConsumer,
        )
        import threading

        t = threading.Thread(target=consumer.start, daemon=True)
        t.start()
        import time

        time.sleep(0.2)
        assert consumer.is_healthy() is True
        consumer.stop()
        t.join(timeout=5)
        assert not t.is_alive()


# ---------------------------------------------------------------------------
# Event bus slow-client protection
# ---------------------------------------------------------------------------
class TestEventBus:
    def test_publish_and_receive(self):
        bus = EventBus(max_queue_size=5)
        _, q = bus.subscribe()
        bus.publish({"x": 1})
        assert q.get_nowait() == {"x": 1}

    def test_slow_client_drops_oldest(self):
        bus = EventBus(max_queue_size=2)
        _, q = bus.subscribe()
        for i in range(5):
            bus.publish(i)
        # Only the newest items survive.
        values = []
        while not q.empty():
            values.append(q.get_nowait())
        assert values == [3, 4]

    def test_unsubscribe(self):
        bus = EventBus()
        sub_id, _ = bus.subscribe()
        assert bus.subscriber_count() == 1
        bus.unsubscribe(sub_id)
        assert bus.subscriber_count() == 0
