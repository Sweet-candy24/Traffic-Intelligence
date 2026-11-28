from datetime import datetime, timedelta, timezone
import queue
import threading

from fastapi.testclient import TestClient

from src.config import Settings
from src.models import CongestionLevel, TelemetryEvent, ZoneMetrics
from src.pipeline import Pipeline
from src.prediction_engine import PredictionEngine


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


def zone(
    index: float,
    *,
    speed: float = 30.0,
    density: float = 5.0,
    stopped: int = 2,
    zone_id: str = "zone-a",
) -> ZoneMetrics:
    return ZoneMetrics(
        zone_id=zone_id,
        vehicle_count=10,
        active_vehicles=10 - stopped,
        stopped_vehicles=stopped,
        average_speed_kmh=speed,
        density=density,
        congestion_index=index,
        congestion_level=CongestionLevel.MODERATE,
    )


def test_prediction_uses_recent_trend_and_returns_all_horizons():
    engine = PredictionEngine(make_settings())
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    for offset, index, speed in [(0, 0.30, 30), (2, 0.35, 27), (4, 0.40, 24)]:
        engine.observe([zone(index, speed=speed)], start + timedelta(seconds=offset))

    result = engine.predict([zone(0.40, speed=24)], start + timedelta(seconds=4))
    forecasts = result.zones[0].forecasts

    assert [forecast.horizon_minutes for forecast in forecasts] == [5, 10, 15]
    assert all(forecast.available for forecast in forecasts)
    assert forecasts[0].predicted_congestion_index > 0.40
    assert forecasts[0].congestion_level in {
        CongestionLevel.MODERATE,
        CongestionLevel.HEAVY,
        CongestionLevel.GRIDLOCK,
    }
    assert result.event_type == "traffic.predictions"
    assert result.is_ml_trained is False
    assert result.zones[0].current_metrics.congestion_index == 0.40


def test_insufficient_history_returns_explicit_unavailable_forecasts():
    engine = PredictionEngine(make_settings())
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    engine.observe([zone(0.4)], now)

    forecasts = engine.predict([zone(0.4)], now).zones[0].forecasts

    assert len(forecasts) == 3
    assert all(not forecast.available for forecast in forecasts)
    assert all(forecast.predicted_congestion_index is None for forecast in forecasts)
    assert all(forecast.congestion_level == CongestionLevel.UNKNOWN for forecast in forecasts)
    assert all(forecast.confidence == 0 for forecast in forecasts)
    assert all("Insufficient" in forecast.reason for forecast in forecasts)


def test_smoothing_rejects_an_isolated_noisy_measurement():
    settings = make_settings()
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    stable = PredictionEngine(settings)
    noisy = PredictionEngine(settings)

    for offset in range(8):
        measurement = zone(0.4, speed=30, density=5)
        timestamp = start + timedelta(seconds=offset * 2)
        stable.observe([measurement], timestamp)
        noisy.observe([measurement], timestamp)

    noisy.observe(
        [zone(0.98, speed=0, density=25, stopped=10)],
        start + timedelta(seconds=16),
    )
    stable.observe([zone(0.4, speed=30, density=5)], start + timedelta(seconds=16))
    current_time = start + timedelta(seconds=16)

    stable_forecast = stable.predict([zone(0.4)], current_time).zones[0].forecasts
    noisy_forecast = noisy.predict(
        [zone(0.98, speed=0, density=25, stopped=10)], current_time
    ).zones[0].forecasts

    assert [
        forecast.predicted_congestion_index for forecast in stable_forecast
    ] == [
        forecast.predicted_congestion_index for forecast in noisy_forecast
    ]
    assert noisy_forecast[0].confidence_type == "heuristic_support_score"


def test_smoothing_limits_forecast_oscillation_from_alternating_noise():
    engine = PredictionEngine(make_settings())
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    forecast_values = []

    for offset in range(16):
        index = 0.4 if offset < 8 or offset % 2 == 0 else 0.95
        timestamp = start + timedelta(seconds=offset * 2)
        measured = zone(index, speed=30, density=5)
        engine.observe([measured], timestamp)
        if offset >= 7:
            forecast = engine.predict([measured], timestamp).zones[0].forecasts[0]
            forecast_values.append(forecast.predicted_congestion_index)

    available_values = [value for value in forecast_values if value is not None]
    assert max(available_values) - min(available_values) < 0.1


def test_smoothing_tracks_a_sustained_abrupt_congestion_change():
    engine = PredictionEngine(make_settings())
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    for offset in range(8):
        engine.observe(
            [zone(0.2, speed=48, density=3, stopped=0)],
            start + timedelta(seconds=offset * 2),
        )
    before = engine.predict(
        [zone(0.2, speed=48, density=3, stopped=0)],
        start + timedelta(seconds=14),
    ).zones[0].forecasts[0].predicted_congestion_index

    for offset in range(8, 14):
        engine.observe(
            [zone(0.78, speed=6, density=18, stopped=6)],
            start + timedelta(seconds=offset * 2),
        )
    after = engine.predict(
        [zone(0.78, speed=6, density=18, stopped=6)],
        start + timedelta(seconds=26),
    ).zones[0].forecasts[0].predicted_congestion_index

    assert before is not None
    assert after is not None
    assert after > before + 0.2


def test_forecast_index_is_bounded_and_existing_thresholds_are_preserved():
    engine = PredictionEngine(make_settings())
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)

    for offset in range(4):
        engine.observe(
            [zone(0.0, speed=60, density=0, stopped=0)],
            start + timedelta(seconds=offset * 2),
        )
    low = engine.predict(
        [zone(0.0, speed=60, density=0, stopped=0)],
        start + timedelta(seconds=6),
    ).zones[0].forecasts

    high_engine = PredictionEngine(make_settings())
    for offset in range(4):
        high_engine.observe(
            [zone(1.0, speed=0, density=25, stopped=10)],
            start + timedelta(seconds=offset * 2),
        )
    high = high_engine.predict(
        [zone(1.0, speed=0, density=25, stopped=10)],
        start + timedelta(seconds=6),
    ).zones[0].forecasts

    assert all(forecast.predicted_congestion_index == 0.015 for forecast in low)
    assert all(forecast.predicted_congestion_index == 1.0 for forecast in high)
    assert [forecast.congestion_level for forecast in high] == [
        CongestionLevel.GRIDLOCK
    ] * 3


def test_confidence_increases_with_more_stable_recent_measurements():
    engine = PredictionEngine(make_settings())
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    small_history = [zone(0.4)] * 3
    for offset, metric in enumerate(small_history):
        engine.observe([metric], start + timedelta(seconds=offset * 2))
    small_confidence = engine.predict(
        [zone(0.4)], start + timedelta(seconds=4)
    ).zones[0].forecasts[0].confidence

    for offset in range(3, 10):
        engine.observe([zone(0.4)], start + timedelta(seconds=offset * 2))
    large_confidence = engine.predict(
        [zone(0.4)], start + timedelta(seconds=18)
    ).zones[0].forecasts[0].confidence

    assert 0 < small_confidence < large_confidence <= 1
    assert (
        engine.predict([zone(0.4)], start + timedelta(seconds=18))
        .zones[0]
        .forecasts[0]
        .confidence
        > engine.predict([zone(0.4)], start + timedelta(seconds=18))
        .zones[0]
        .forecasts[2]
        .confidence
    )


def test_predictions_api_returns_current_and_zone_estimates():
    settings = make_settings()
    pipeline = Pipeline(settings)
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    for offset, speed in [(0, 30), (2, 25), (4, 20)]:
        pipeline.process_event(
            TelemetryEvent(
                vehicle_id="V1",
                vehicle_type="car",
                latitude=19.0,
                longitude=72.0,
                speed_kmh=speed,
                zone_id="zone-a",
                event_time=start + timedelta(seconds=offset),
            ),
            start + timedelta(seconds=offset),
        )
        pipeline.build_prediction_envelope(
            start + timedelta(seconds=offset), observe=True
        )

    from src.api.app import create_app

    with TestClient(create_app(pipeline=pipeline, settings=settings)) as client:
        all_zones = client.get("/api/v1/predictions")
        evaluation = client.get("/api/v1/predictions/evaluation")
        one_zone = client.get("/api/v1/predictions/zone-a")
        missing_zone = client.get("/api/v1/predictions/missing")

    assert all_zones.status_code == 200
    assert all_zones.json()["event_type"] == "traffic.predictions"
    assert all_zones.json()["zones"][0]["current_metrics"]["zone_id"] == "zone-a"
    assert len(all_zones.json()["zones"][0]["forecasts"]) == 3
    assert evaluation.status_code == 200
    assert evaluation.json()["horizons"][0]["mae"] is None
    assert one_zone.status_code == 200
    assert one_zone.json()["zone_id"] == "zone-a"
    assert missing_zone.status_code == 404


def test_prediction_websocket_event_is_separate_from_measured_metrics():
    settings = make_settings()
    pipeline = Pipeline(settings)
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    pipeline.process_event(
        TelemetryEvent(
            vehicle_id="V1",
            vehicle_type="car",
            latitude=19.0,
            longitude=72.0,
            speed_kmh=25,
            zone_id="zone-a",
            event_time=now,
        ),
        now,
    )
    pipeline.build_envelope(now)
    pipeline.build_prediction_envelope(now, observe=True)

    from src.api.app import create_app

    with TestClient(create_app(pipeline=pipeline, settings=settings)) as client:
        with client.websocket_connect("/ws/metrics") as websocket:
            first = websocket.receive_json()
            second = websocket.receive_json()

    assert first["event_type"] == "traffic.metrics"
    assert second["event_type"] == "traffic.predictions"
    assert second["is_ml_trained"] is False


def test_periodic_publish_loop_emits_prediction_updates():
    settings = make_settings(kafka_results_publish_interval_seconds=0.01)
    pipeline = Pipeline(settings)
    pipeline.results_publisher = _NoOpResultsPublisher()
    start = datetime.now(timezone.utc)
    pipeline.process_event(
        TelemetryEvent(
            vehicle_id="V1",
            vehicle_type="car",
            latitude=19.0,
            longitude=72.0,
            speed_kmh=25,
            zone_id="zone-a",
            event_time=start,
        ),
        start,
    )
    subscriber_id, events = pipeline.bus.subscribe()
    publisher = threading.Thread(target=pipeline._publish_loop)
    publisher.start()
    prediction_event = None
    try:
        while prediction_event is None:
            event = events.get(timeout=1)
            if event.get("event_type") == "traffic.predictions":
                prediction_event = event
    finally:
        pipeline._stop_event.set()
        publisher.join(timeout=1)
        pipeline.bus.unsubscribe(subscriber_id)

    assert prediction_event is not None
    assert prediction_event["is_ml_trained"] is False


class _NoOpResultsPublisher:
    def publish(self, summary, zones):
        return None
