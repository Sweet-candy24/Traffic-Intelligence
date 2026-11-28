from datetime import datetime, timedelta, timezone

from src.models import (
    CongestionForecast,
    CongestionLevel,
    PredictionEnvelope,
    ZoneMetrics,
    ZonePrediction,
)
from src.prediction_evaluator import PredictionEvaluator
from src.prediction_engine import HORIZONS_MINUTES


def zone(index: float) -> ZoneMetrics:
    return ZoneMetrics(
        zone_id="zone-a",
        vehicle_count=5,
        active_vehicles=5,
        average_speed_kmh=30,
        density=5,
        congestion_index=index,
        congestion_level=CongestionLevel.MODERATE,
    )


def forecast_envelope(
    issued_at: datetime, predicted_index: float
) -> PredictionEnvelope:
    return PredictionEnvelope(
        generated_at=issued_at,
        zones=[
            ZonePrediction(
                zone_id="zone-a",
                current_metrics=zone(predicted_index),
                forecasts=[
                    CongestionForecast(
                        horizon_minutes=horizon,
                        predicted_congestion_index=predicted_index,
                        congestion_level=CongestionLevel.MODERATE,
                        confidence=0.5,
                        available=True,
                    )
                    for horizon in HORIZONS_MINUTES
                ],
            )
        ],
    )


def test_evaluation_matches_real_measurements_at_each_forecast_horizon():
    evaluator = PredictionEvaluator()
    issued_at = datetime(2026, 11, 29, tzinfo=timezone.utc)
    evaluator.record_forecasts(forecast_envelope(issued_at, 0.4))

    for horizon in HORIZONS_MINUTES:
        evaluator.observe(
            [zone(0.6)],
            issued_at + timedelta(minutes=horizon),
        )

    result = evaluator.snapshot(issued_at + timedelta(minutes=15))

    assert [item.sample_count for item in result.horizons] == [1, 1, 1]
    assert all(item.mae is None for item in result.horizons)
    assert all(not item.available for item in result.horizons)


def test_mae_is_reported_after_minimum_actual_matches_including_zero_error():
    evaluator = PredictionEvaluator()
    issued_at = datetime(2026, 11, 29, tzinfo=timezone.utc)
    for offset in range(3):
        evaluator.record_forecasts(
            forecast_envelope(issued_at + timedelta(seconds=offset), 0.4)
        )

    for horizon in HORIZONS_MINUTES:
        evaluator.observe(
            [zone(0.4)],
            issued_at + timedelta(minutes=horizon, seconds=2),
        )

    result = evaluator.snapshot(issued_at + timedelta(minutes=15, seconds=2))

    assert [item.sample_count for item in result.horizons] == [3, 3, 3]
    assert all(item.available for item in result.horizons)
    assert all(item.mae == 0.0 for item in result.horizons)
    assert all(item.reason is None for item in result.horizons)


def test_mae_uses_absolute_forecast_to_measurement_differences():
    evaluator = PredictionEvaluator()
    issued_at = datetime(2026, 11, 29, tzinfo=timezone.utc)
    for offset in range(3):
        evaluator.record_forecasts(
            forecast_envelope(issued_at + timedelta(seconds=offset), 0.2)
        )

    for horizon in HORIZONS_MINUTES:
        evaluator.observe(
            [zone(0.7)],
            issued_at + timedelta(minutes=horizon, seconds=2),
        )

    result = evaluator.snapshot()

    assert all(item.available for item in result.horizons)
    assert all(item.mae == 0.5 for item in result.horizons)


def test_insufficient_evaluation_is_unavailable_not_zero_error():
    result = PredictionEvaluator().snapshot()

    assert all(item.sample_count == 0 for item in result.horizons)
    assert all(item.mae is None for item in result.horizons)
    assert all(not item.available for item in result.horizons)
    assert all("Insufficient" in item.reason for item in result.horizons)


def test_late_actual_measurement_is_not_misrepresented_as_horizon_matched():
    evaluator = PredictionEvaluator()
    issued_at = datetime(2026, 11, 29, tzinfo=timezone.utc)
    evaluator.record_forecasts(forecast_envelope(issued_at, 0.4))

    evaluator.observe([zone(0.6)], issued_at + timedelta(minutes=5, seconds=61))

    result = evaluator.snapshot()
    assert result.horizons[0].sample_count == 0
    assert result.horizons[0].mae is None
