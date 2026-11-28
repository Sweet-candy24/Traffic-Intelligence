"""Pydantic models: telemetry input (both formats) and results output envelope."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


def _parse_timestamp(value: Any) -> datetime:
    """Parse an ISO-8601 timestamp (with 'Z' support) into an aware datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, tz=timezone.utc)
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"Invalid timestamp: {value!r}") from exc
    else:
        raise ValueError(f"Unsupported timestamp type: {type(value).__name__}")

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CongestionLevel(str, Enum):
    FREE_FLOW = "FREE_FLOW"
    MODERATE = "MODERATE"
    HEAVY = "HEAVY"
    GRIDLOCK = "GRIDLOCK"
    UNKNOWN = "UNKNOWN"


class AlertSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class AlertStatus(str, Enum):
    ACTIVE = "ACTIVE"
    RESOLVED = "RESOLVED"


class AlertType(str, Enum):
    CONGESTION = "CONGESTION"
    SUDDEN_SLOWDOWN = "SUDDEN_SLOWDOWN"
    STOPPED_VEHICLE = "STOPPED_VEHICLE"


class TrafficAlert(BaseModel):
    alert_id: str
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    description: str
    zone_id: Optional[str] = None
    vehicle_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: AlertStatus = AlertStatus.ACTIVE


class TelemetryEvent(BaseModel):
    """Normalised vehicle telemetry event supporting both message formats.

    New format uses ``speed_kmh`` and ``event_time``.
    Legacy format uses ``speed`` and ``timestamp``.
    """

    vehicle_id: str
    vehicle_type: str = "unknown"
    latitude: float
    longitude: float
    speed_kmh: float
    zone_id: str = "unknown"
    event_time: datetime

    @model_validator(mode="before")
    @classmethod
    def _normalise_legacy(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        normalised = dict(data)
        # speed_kmh <- speed_kmh or legacy speed
        if normalised.get("speed_kmh") is None and normalised.get("speed") is not None:
            normalised["speed_kmh"] = normalised["speed"]
        # event_time <- event_time or legacy timestamp
        if normalised.get("event_time") is None and normalised.get("timestamp") is not None:
            normalised["event_time"] = normalised["timestamp"]
        return normalised

    @field_validator("vehicle_id")
    @classmethod
    def _non_empty_vehicle_id(cls, value: str) -> str:
        if value is None or str(value).strip() == "":
            raise ValueError("vehicle_id must be a non-empty string")
        return str(value).strip()

    @field_validator("latitude")
    @classmethod
    def _valid_latitude(cls, value: float) -> float:
        if value is None or not (-90.0 <= float(value) <= 90.0):
            raise ValueError(f"latitude out of range: {value!r}")
        return float(value)

    @field_validator("longitude")
    @classmethod
    def _valid_longitude(cls, value: float) -> float:
        if value is None or not (-180.0 <= float(value) <= 180.0):
            raise ValueError(f"longitude out of range: {value!r}")
        return float(value)

    @field_validator("speed_kmh")
    @classmethod
    def _non_negative_speed(cls, value: float) -> float:
        if value is None or float(value) < 0:
            raise ValueError(f"speed_kmh must be non-negative: {value!r}")
        return float(value)

    @field_validator("event_time", mode="before")
    @classmethod
    def _parse_event_time(cls, value: Any) -> datetime:
        return _parse_timestamp(value)


class VehicleSnapshot(BaseModel):
    """A single vehicle's latest known state."""

    vehicle_id: str
    vehicle_type: str
    latitude: float
    longitude: float
    speed_kmh: float
    zone_id: str
    event_time: datetime
    received_at: datetime


class ZoneMetrics(BaseModel):
    zone_id: str
    vehicle_count: int = 0
    active_vehicles: int = 0
    stopped_vehicles: int = 0
    average_speed_kmh: float = 0.0
    density: float = 0.0
    congestion_index: float = 0.0
    congestion_level: CongestionLevel = CongestionLevel.UNKNOWN


class CongestionForecast(BaseModel):
    """A trend-based estimate for a future horizon, not a measured metric."""

    horizon_minutes: int
    predicted_congestion_index: Optional[float] = None
    congestion_level: CongestionLevel = CongestionLevel.UNKNOWN
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_type: str = "heuristic_support_score"
    available: bool
    reason: Optional[str] = None


class ZonePrediction(BaseModel):
    """Measured current zone metrics paired with future estimates."""

    zone_id: str
    current_metrics: ZoneMetrics
    forecasts: List[CongestionForecast] = Field(default_factory=list)


class PredictionEnvelope(BaseModel):
    """Prediction event envelope kept distinct from measured metrics."""

    event_type: str = "traffic.predictions"
    schema_version: str = "1.0"
    generated_at: datetime
    method: str = "smoothed_robust_trend"
    is_ml_trained: bool = False
    zones: List[ZonePrediction] = Field(default_factory=list)


class PredictionHorizonEvaluation(BaseModel):
    """Observed forecast error for one horizon, when enough matches exist."""

    horizon_minutes: int
    mae: Optional[float] = Field(default=None, ge=0.0)
    sample_count: int = Field(ge=0)
    minimum_samples_required: int = Field(ge=1)
    available: bool
    reason: Optional[str] = None


class PredictionEvaluation(BaseModel):
    """Aggregated forecast-versus-measurement evaluation by horizon."""

    generated_at: datetime
    minimum_samples_required: int
    horizons: List[PredictionHorizonEvaluation] = Field(default_factory=list)


class SummaryMetrics(BaseModel):
    total_vehicles: int = 0
    active_vehicles: int = 0
    stopped_vehicles: int = 0
    average_speed_kmh: float = 0.0
    vehicle_density: float = 0.0
    congestion_index: float = 0.0
    congestion_level: CongestionLevel = CongestionLevel.UNKNOWN
    window_seconds: int = 0


class ResultsEnvelope(BaseModel):
    """Versioned JSON event envelope published to the results topic."""

    event_type: str = "traffic.metrics"
    schema_version: str = "1.0"
    generated_at: datetime
    summary: SummaryMetrics
    zones: List[ZoneMetrics] = Field(default_factory=list)


class DeadLetterRecord(BaseModel):
    """A message that could not be processed and is routed to the DLT."""

    event_type: str = "traffic.dead-letter"
    schema_version: str = "1.0"
    failed_at: datetime
    source_topic: str
    source_partition: Optional[int] = None
    source_offset: Optional[int] = None
    error: str
    raw_payload: Optional[str] = None


def build_results_envelope(
    summary: SummaryMetrics, zones: List[ZoneMetrics]
) -> ResultsEnvelope:
    return ResultsEnvelope(
        generated_at=datetime.now(timezone.utc),
        summary=summary,
        zones=zones,
    )


def build_dead_letter(
    *,
    source_topic: str,
    error: str,
    raw_payload: Optional[str],
    source_partition: Optional[int] = None,
    source_offset: Optional[int] = None,
) -> DeadLetterRecord:
    return DeadLetterRecord(
        failed_at=datetime.now(timezone.utc),
        source_topic=source_topic,
        source_partition=source_partition,
        source_offset=source_offset,
        error=error,
        raw_payload=raw_payload,
    )
