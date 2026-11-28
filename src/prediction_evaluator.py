"""In-memory evaluation of issued predictions against later measurements."""
from __future__ import annotations

import threading
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Deque, Dict, Iterable, Tuple

from .models import (
    PredictionEnvelope,
    PredictionEvaluation,
    PredictionHorizonEvaluation,
    ZoneMetrics,
)
from .prediction_engine import HORIZONS_MINUTES

MIN_EVALUATION_SAMPLES = 3
MAX_ERRORS_PER_HORIZON = 1000
MAX_PENDING_PER_ZONE_HORIZON = 1000
MAX_OBSERVATION_DELAY_SECONDS = 60.0


@dataclass(frozen=True)
class _PendingForecast:
    target_timestamp: float
    predicted_index: float


class PredictionEvaluator:
    """Compare stored forecasts with the first real measurement at/after target.

    The evaluator starts empty and stores no synthetic or backfilled history.
    An actual measurement arriving more than one minute after a forecast's
    target is excluded rather than treated as a horizon-matched observation.
    """

    def __init__(self) -> None:
        self._pending: Dict[Tuple[str, int], Deque[_PendingForecast]] = defaultdict(
            lambda: deque(maxlen=MAX_PENDING_PER_ZONE_HORIZON)
        )
        self._absolute_errors: Dict[int, Deque[float]] = {
            horizon: deque(maxlen=MAX_ERRORS_PER_HORIZON)
            for horizon in HORIZONS_MINUTES
        }
        self._lock = threading.RLock()

    def record_forecasts(self, envelope: PredictionEnvelope) -> None:
        """Store only available forecasts actually produced by the engine."""
        issued_at = envelope.generated_at.timestamp()
        with self._lock:
            self._discard_expired(issued_at)
            for zone in envelope.zones:
                for forecast in zone.forecasts:
                    predicted_index = forecast.predicted_congestion_index
                    if (
                        forecast.horizon_minutes not in self._absolute_errors
                        or not forecast.available
                        or predicted_index is None
                    ):
                        continue
                    key = (zone.zone_id, forecast.horizon_minutes)
                    self._pending[key].append(
                        _PendingForecast(
                            target_timestamp=issued_at
                            + forecast.horizon_minutes * 60,
                            predicted_index=predicted_index,
                        )
                    )

    def observe(self, zones: Iterable[ZoneMetrics], now: datetime) -> None:
        """Match due forecasts to actual zone measurements and store absolute errors."""
        measured_at = now.timestamp()
        with self._lock:
            self._discard_expired(measured_at)
            for zone in zones:
                for horizon in HORIZONS_MINUTES:
                    pending = self._pending.get((zone.zone_id, horizon))
                    if pending is None:
                        continue
                    while pending and pending[0].target_timestamp <= measured_at:
                        forecast = pending.popleft()
                        if (
                            measured_at - forecast.target_timestamp
                            <= MAX_OBSERVATION_DELAY_SECONDS
                        ):
                            self._absolute_errors[horizon].append(
                                abs(zone.congestion_index - forecast.predicted_index)
                            )

    def snapshot(self, now: datetime | None = None) -> PredictionEvaluation:
        """Return MAE only when a horizon has enough actual comparisons."""
        generated_at = now or datetime.now(timezone.utc)
        with self._lock:
            horizons = []
            for horizon in HORIZONS_MINUTES:
                errors = self._absolute_errors[horizon]
                sample_count = len(errors)
                available = sample_count >= MIN_EVALUATION_SAMPLES
                horizons.append(
                    PredictionHorizonEvaluation(
                        horizon_minutes=horizon,
                        mae=round(sum(errors) / sample_count, 4)
                        if available
                        else None,
                        sample_count=sample_count,
                        minimum_samples_required=MIN_EVALUATION_SAMPLES,
                        available=available,
                        reason=None
                        if available
                        else (
                            "Insufficient forecast-versus-measurement samples "
                            f"({sample_count}/{MIN_EVALUATION_SAMPLES}); MAE is unavailable."
                        ),
                    )
                )
        return PredictionEvaluation(
            generated_at=generated_at,
            minimum_samples_required=MIN_EVALUATION_SAMPLES,
            horizons=horizons,
        )

    def _discard_expired(self, timestamp: float) -> None:
        expired_keys = []
        for key, pending in self._pending.items():
            while (
                pending
                and timestamp - pending[0].target_timestamp
                > MAX_OBSERVATION_DELAY_SECONDS
            ):
                pending.popleft()
            if not pending:
                expired_keys.append(key)
        for key in expired_keys:
            self._pending.pop(key, None)
