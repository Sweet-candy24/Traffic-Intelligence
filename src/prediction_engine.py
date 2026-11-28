"""Replaceable, trend-based congestion prediction engine."""
from __future__ import annotations

import math
import statistics
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Deque, Dict, Iterable, List, Protocol

from .config import Settings
from .metrics_engine import classify_congestion
from .models import (
    CongestionForecast,
    CongestionLevel,
    PredictionEnvelope,
    ZoneMetrics,
    ZonePrediction,
)

HORIZONS_MINUTES = (5, 10, 15)
HISTORY_WINDOW_SECONDS = 300
MAX_HISTORY_SAMPLES = 30
MIN_HISTORY_SAMPLES = 3
MIN_HISTORY_SPAN_SECONDS = 2.0
SMOOTHING_ALPHA = 0.5
SMOOTHING_WINDOW = 5
FORECAST_INDEX_FLOOR = 0.015
TREND_TIME_CONSTANT_SECONDS = 300.0


class CongestionPredictor(Protocol):
    """Interface implemented by replaceable congestion estimators."""

    def observe(self, zones: Iterable[ZoneMetrics], now: datetime) -> None: ...

    def predict(
        self, zones: Iterable[ZoneMetrics], now: datetime | None = None
    ) -> PredictionEnvelope: ...


@dataclass(frozen=True)
class _Measurement:
    timestamp: float
    congestion_index: float
    average_speed_kmh: float
    density: float
    stopped_fraction: float


class PredictionEngine:
    """Estimates congestion from recent measured zone metrics.

    This deterministic estimator keeps only a bounded in-memory history and
    can be replaced without changing the API or prediction response models.
    Its confidence score is a heuristic support score, not a probability.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._history: Dict[str, Deque[_Measurement]] = {}
        self._lock = threading.RLock()

    def observe(self, zones: Iterable[ZoneMetrics], now: datetime) -> None:
        """Record one periodic measured snapshot per zone."""
        timestamp = now.timestamp()
        with self._lock:
            for zone in zones:
                if zone.vehicle_count <= 0:
                    continue
                history = self._history.setdefault(
                    zone.zone_id, deque(maxlen=MAX_HISTORY_SAMPLES)
                )
                if history and timestamp <= history[-1].timestamp:
                    continue
                history.append(
                    _Measurement(
                        timestamp=timestamp,
                        congestion_index=zone.congestion_index,
                        average_speed_kmh=zone.average_speed_kmh,
                        density=zone.density,
                        stopped_fraction=zone.stopped_vehicles / zone.vehicle_count,
                    )
                )

    def predict(
        self, zones: Iterable[ZoneMetrics], now: datetime | None = None
    ) -> PredictionEnvelope:
        """Build estimates against current measured metrics without recording."""
        generated_at = now or datetime.now(timezone.utc)
        timestamp = generated_at.timestamp()
        predictions: List[ZonePrediction] = []
        with self._lock:
            for zone in sorted(zones, key=lambda metric: metric.zone_id):
                samples = [
                    sample
                    for sample in self._history.get(zone.zone_id, ())
                    if timestamp - HISTORY_WINDOW_SECONDS <= sample.timestamp <= timestamp
                ]
                forecasts = [
                    self._forecast(samples, horizon)
                    for horizon in HORIZONS_MINUTES
                ]
                predictions.append(
                    ZonePrediction(
                        zone_id=zone.zone_id,
                        current_metrics=zone,
                        forecasts=forecasts,
                    )
                )
        return PredictionEnvelope(generated_at=generated_at, zones=predictions)

    def _forecast(
        self, samples: List[_Measurement], horizon: int
    ) -> CongestionForecast:
        enough_data = (
            len(samples) >= MIN_HISTORY_SAMPLES
            and samples[-1].timestamp - samples[0].timestamp
            >= MIN_HISTORY_SPAN_SECONDS
        )
        if not enough_data:
            return CongestionForecast(
                horizon_minutes=horizon,
                confidence=0.0,
                available=False,
                reason="Insufficient recent measurements; at least 3 samples over 2 seconds are required.",
            )

        elapsed = [sample.timestamp - samples[0].timestamp for sample in samples]
        smoothed_index = _smooth_series(
            [sample.congestion_index for sample in samples]
        )
        smoothed_speed = _smooth_series(
            [sample.average_speed_kmh for sample in samples]
        )
        smoothed_density = _smooth_series([sample.density for sample in samples])
        smoothed_stopped = _smooth_series(
            [sample.stopped_fraction for sample in samples]
        )
        recent_index = statistics.median(smoothed_index[-SMOOTHING_WINDOW:])
        recent_speed = statistics.median(smoothed_speed[-SMOOTHING_WINDOW:])
        recent_density = statistics.median(smoothed_density[-SMOOTHING_WINDOW:])
        recent_stopped = statistics.median(smoothed_stopped[-SMOOTHING_WINDOW:])
        index_slope = _robust_slope(elapsed, smoothed_index)
        speed_slope = _robust_slope(elapsed, smoothed_speed)
        density_slope = _robust_slope(elapsed, smoothed_density)
        stopped_slope = _robust_slope(elapsed, smoothed_stopped)
        horizon_seconds = horizon * 60
        effective_seconds = TREND_TIME_CONSTANT_SECONDS * (
            1.0 - math.exp(-horizon_seconds / TREND_TIME_CONSTANT_SECONDS)
        )

        trend_projection = _clamp(
            recent_index + index_slope * effective_seconds,
            FORECAST_INDEX_FLOOR,
            1.0,
        )
        projected_speed = max(0.0, recent_speed + speed_slope * effective_seconds)
        projected_density = max(
            0.0, recent_density + density_slope * effective_seconds
        )
        projected_stopped = _clamp(
            recent_stopped + stopped_slope * effective_seconds, 0.0, 1.0
        )
        driver_projection = _congestion_from_drivers(
            projected_speed, projected_density, projected_stopped
        )
        index = round(
            _clamp(
                0.5 * trend_projection + 0.5 * driver_projection,
                FORECAST_INDEX_FLOOR,
                1.0,
            ),
            4,
        )
        confidence = round(_confidence(samples, horizon), 4)
        return CongestionForecast(
            horizon_minutes=horizon,
            predicted_congestion_index=index,
            congestion_level=classify_congestion(index, self._settings),
            confidence=confidence,
            available=True,
        )


def _smooth_series(values: List[float]) -> List[float]:
    """Apply a trailing median filter followed by a causal EWMA."""
    filtered = [
        statistics.median(
            values[max(0, index - SMOOTHING_WINDOW + 1) : index + 1]
        )
        for index in range(len(values))
    ]
    smoothed: List[float] = []
    for value in filtered:
        if not smoothed:
            smoothed.append(value)
        else:
            smoothed.append(
                SMOOTHING_ALPHA * value
                + (1.0 - SMOOTHING_ALPHA) * smoothed[-1]
            )
    return smoothed


def _robust_slope(times: List[float], values: List[float]) -> float:
    """Return the median pairwise slope, resistant to isolated outliers."""
    pairwise_slopes = [
        (values[right] - values[left]) / (times[right] - times[left])
        for left in range(len(times))
        for right in range(left + 1, len(times))
        if times[right] > times[left]
    ]
    return statistics.median(pairwise_slopes) if pairwise_slopes else 0.0


def _congestion_from_drivers(
    average_speed_kmh: float, density: float, stopped_fraction: float
) -> float:
    speed_factor = _clamp(1.0 - average_speed_kmh / 60.0, 0.0, 1.0)
    density_factor = _clamp(density / 20.0, 0.0, 1.0)
    return _clamp(
        0.5 * speed_factor + 0.3 * density_factor + 0.2 * stopped_fraction,
        FORECAST_INDEX_FLOOR,
        1.0,
    )


def _confidence(samples: List[_Measurement], horizon: int) -> float:
    """Estimate support from history volume, age coverage, and trend stability."""
    count_support = min(1.0, len(samples) / 6.0)
    span = samples[-1].timestamp - samples[0].timestamp
    time_support = min(1.0, span / 20.0)
    changes = [
        abs(right.congestion_index - left.congestion_index)
        for left, right in zip(samples, samples[1:])
    ]
    volatility = sum(changes) / len(changes) if changes else 0.0
    stability = 1.0 / (1.0 + 4.0 * volatility)
    horizon_support = max(0.5, 1.0 - horizon / 30.0)
    return _clamp(count_support * time_support * stability * horizon_support, 0.0, 1.0)


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value)) if math.isfinite(value) else minimum
