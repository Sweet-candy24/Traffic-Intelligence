from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from src.alert_manager import AlertManager
from src.config import Settings
from src.models import (
    AlertSeverity,
    AlertStatus,
    AlertType,
    CongestionLevel,
    TelemetryEvent,
    ZoneMetrics,
)
from src.pipeline import Pipeline


def make_settings(**overrides) -> Settings:
    settings = dict(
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
        http_server_host="127.0.0.1",
        http_server_port=8000,
        log_level="INFO",
        consumer_enabled=False,
        stopped_vehicle_duration_seconds=10,
        alert_cooldown_seconds=60,
        sudden_slowdown_percent=30.0,
        sudden_slowdown_min_drop_kmh=5.0,
    )
    settings.update(overrides)
    return Settings(**settings)


def make_zone(
    level: CongestionLevel,
    speed: float = 20.0,
    zone_id: str = "zone-a",
) -> ZoneMetrics:
    return ZoneMetrics(
        zone_id=zone_id,
        vehicle_count=10,
        average_speed_kmh=speed,
        congestion_level=level,
    )


def test_congestion_alert_transitions_escalate_and_resolve_without_duplicates():
    manager = AlertManager(make_settings())
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    created = manager.evaluate([make_zone(CongestionLevel.HEAVY)], [], now)
    assert len(created) == 1
    assert created[0].alert_type == AlertType.CONGESTION
    assert created[0].severity == AlertSeverity.WARNING

    assert manager.evaluate([make_zone(CongestionLevel.HEAVY, speed=15)], [], now) == []
    escalated = manager.evaluate([make_zone(CongestionLevel.GRIDLOCK)], [], now)
    assert len(escalated) == 1
    assert escalated[0].alert_id == created[0].alert_id
    assert escalated[0].severity == AlertSeverity.CRITICAL

    resolved = manager.evaluate([make_zone(CongestionLevel.FREE_FLOW)], [], now)
    assert len(resolved) == 1
    assert resolved[0].status == AlertStatus.RESOLVED
    assert manager.counts()["active"] == 0


def test_congestion_cooldown_limits_reentry_until_cooldown_expires():
    manager = AlertManager(make_settings(alert_cooldown_seconds=60))
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    manager.evaluate([make_zone(CongestionLevel.HEAVY)], [], now)
    manager.evaluate([make_zone(CongestionLevel.FREE_FLOW)], [], now)

    assert manager.evaluate(
        [make_zone(CongestionLevel.HEAVY)], [], now + timedelta(seconds=30)
    ) == []
    assert manager.counts()["total"] == 1

    new_alert = manager.evaluate(
        [make_zone(CongestionLevel.HEAVY)], [], now + timedelta(seconds=61)
    )
    assert len(new_alert) == 1
    assert manager.counts()["active"] == 1
    assert manager.counts()["total"] == 2


def test_sudden_slowdown_detects_drop_once_and_resolves_on_recovery():
    manager = AlertManager(make_settings())
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    assert manager.evaluate([make_zone(CongestionLevel.FREE_FLOW, 30)], [], now) == []
    alert = manager.evaluate(
        [make_zone(CongestionLevel.FREE_FLOW, 18)], [], now + timedelta(seconds=2)
    )
    assert len(alert) == 1
    assert alert[0].alert_type == AlertType.SUDDEN_SLOWDOWN

    assert manager.evaluate(
        [make_zone(CongestionLevel.FREE_FLOW, 17)], [], now + timedelta(seconds=4)
    ) == []
    resolved = manager.evaluate(
        [make_zone(CongestionLevel.FREE_FLOW, 28)], [], now + timedelta(seconds=6)
    )
    assert len(resolved) == 1
    assert resolved[0].status == AlertStatus.RESOLVED


def test_stopped_vehicle_alert_uses_duration_and_resolves_when_moving():
    settings = make_settings(stopped_vehicle_duration_seconds=10)
    pipeline = Pipeline(settings)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    event = TelemetryEvent(
        vehicle_id="V1",
        vehicle_type="car",
        latitude=19.0,
        longitude=72.0,
        speed_kmh=0,
        zone_id="zone-a",
        event_time=start,
    )
    pipeline.process_event(event, start)

    pipeline.build_envelope(start + timedelta(seconds=9))
    assert not any(
        alert.alert_type == AlertType.STOPPED_VEHICLE
        for alert in pipeline.alerts.list_alerts()
    )
    pipeline.build_envelope(start + timedelta(seconds=10))
    stopped_alert = next(
        alert
        for alert in pipeline.alerts.list_alerts()
        if alert.alert_type == AlertType.STOPPED_VEHICLE
    )
    assert stopped_alert.status == AlertStatus.ACTIVE
    assert stopped_alert.vehicle_id == "V1"

    event = event.model_copy(
        update={"speed_kmh": 20, "event_time": start + timedelta(seconds=11)}
    )
    pipeline.process_event(event, start + timedelta(seconds=11))
    pipeline.build_envelope(start + timedelta(seconds=11))
    resolved = next(
        alert
        for alert in pipeline.alerts.list_alerts()
        if alert.alert_type == AlertType.STOPPED_VEHICLE
    )
    assert resolved.status == AlertStatus.RESOLVED


def test_alerts_api_filters_and_reports_active_severity_counts():
    pipeline = Pipeline(make_settings())
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    pipeline.alerts.evaluate([make_zone(CongestionLevel.GRIDLOCK)], [], now)

    from src.api.app import create_app

    with TestClient(create_app(pipeline=pipeline, settings=make_settings())) as client:
        all_alerts = client.get("/api/v1/alerts")
        critical = client.get("/api/v1/alerts", params={"severity": "CRITICAL"})
        active_counts = client.get("/api/v1/alerts/counts")
        pipeline.alerts.evaluate([make_zone(CongestionLevel.FREE_FLOW)], [], now)
        resolved = client.get("/api/v1/alerts", params={"status": "RESOLVED"})
        resolved_counts = client.get("/api/v1/alerts/counts")

    assert all_alerts.status_code == 200
    assert len(all_alerts.json()) == 1
    assert critical.json()[0]["severity"] == "CRITICAL"
    assert active_counts.json() == {
        "total": 1,
        "active": 1,
        "resolved": 0,
        "by_severity": {"INFO": 0, "WARNING": 0, "CRITICAL": 1},
    }
    assert resolved.json()[0]["status"] == "RESOLVED"
    assert resolved_counts.json() == {
        "total": 1,
        "active": 0,
        "resolved": 1,
        "by_severity": {"INFO": 0, "WARNING": 0, "CRITICAL": 0},
    }


def test_alert_updates_are_published_as_separate_websocket_events():
    settings = make_settings()
    pipeline = Pipeline(settings)
    from src.api.app import create_app

    with TestClient(create_app(pipeline=pipeline, settings=settings)) as client:
        with client.websocket_connect("/ws/metrics") as websocket:
            now = datetime(2026, 1, 1, tzinfo=timezone.utc)
            pipeline.process_event(
                TelemetryEvent(
                    vehicle_id="V1",
                    vehicle_type="car",
                    latitude=19.0,
                    longitude=72.0,
                    speed_kmh=0,
                    zone_id="zone-a",
                    event_time=now,
                ),
                now,
            )
            pipeline.build_envelope(now)
            payload = websocket.receive_json()

    assert payload["event_type"] == "traffic.alert"
    assert payload["alert"]["alert_type"] == "CONGESTION"
