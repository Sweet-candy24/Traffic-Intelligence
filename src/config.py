"""Application configuration loaded entirely from environment variables.

All secrets (SASL password) are read from the environment and never
hardcoded. Missing mandatory variables cause a fast, clear startup failure.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional


class ConfigError(RuntimeError):
    """Raised when a required environment variable is missing or invalid."""


def _get(name: str, default: Optional[str] = None, required: bool = False) -> Optional[str]:
    value = os.environ.get(name, default)
    if required and (value is None or value == ""):
        raise ConfigError(f"Missing required environment variable: {name}")
    return value


def _get_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _get_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _get_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings sourced from environment variables."""

    # --- Kafka connection ---
    kafka_bootstrap_servers: str
    kafka_security_protocol: str
    kafka_sasl_mechanism: str
    kafka_sasl_username: str
    kafka_sasl_password: str

    # --- Kafka topics / group ---
    kafka_telemetry_topic: str
    kafka_results_topic: str
    kafka_dlt_topic: str
    kafka_consumer_group_id: str
    kafka_auto_offset_reset: str

    # --- Processing / publishing ---
    kafka_results_publish_interval_seconds: float
    rolling_window_seconds: int
    vehicle_stale_seconds: int
    stopped_speed_threshold_kmh: float
    density_area_km2: float

    # --- Congestion thresholds (congestion index boundaries) ---
    congestion_moderate_threshold: float
    congestion_heavy_threshold: float
    congestion_gridlock_threshold: float

    # --- HTTP server ---
    http_server_host: str
    http_server_port: int

    # --- Misc ---
    log_level: str
    consumer_enabled: bool

    # --- Alert detection ---
    stopped_vehicle_duration_seconds: int = 60
    alert_cooldown_seconds: int = 300
    sudden_slowdown_percent: float = 30.0
    sudden_slowdown_min_drop_kmh: float = 5.0

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            kafka_bootstrap_servers=_get(
                "KAFKA_BOOTSTRAP_SERVERS", "localhost:9092", required=True
            ),
            kafka_security_protocol=_get("KAFKA_SECURITY_PROTOCOL", "SASL_PLAINTEXT"),
            kafka_sasl_mechanism=_get("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512"),
            kafka_sasl_username=_get("KAFKA_SASL_USERNAME", required=True),
            kafka_sasl_password=_get("KAFKA_SASL_PASSWORD", required=True),
            kafka_telemetry_topic=_get("KAFKA_TELEMETRY_TOPIC", required=True),
            kafka_results_topic=_get("KAFKA_RESULTS_TOPIC", required=True),
            kafka_dlt_topic=_get(
                "KAFKA_DLT_TOPIC",
                f"{_get('KAFKA_RESULTS_TOPIC', 'traffic-results')}-dlt",
            ),
            kafka_consumer_group_id=_get("KAFKA_CONSUMER_GROUP_ID", required=True),
            kafka_auto_offset_reset=_get("KAFKA_AUTO_OFFSET_RESET", "earliest"),
            kafka_results_publish_interval_seconds=_get_float(
                "KAFKA_RESULTS_PUBLISH_INTERVAL_SECONDS", 2.0
            ),
            rolling_window_seconds=_get_int("ROLLING_WINDOW_SECONDS", 300),
            vehicle_stale_seconds=_get_int("VEHICLE_STALE_SECONDS", 300),
            stopped_speed_threshold_kmh=_get_float("STOPPED_SPEED_THRESHOLD_KMH", 5.0),
            density_area_km2=_get_float("DENSITY_AREA_KM2", 1.0),
            congestion_moderate_threshold=_get_float("CONGESTION_MODERATE_THRESHOLD", 0.33),
            congestion_heavy_threshold=_get_float("CONGESTION_HEAVY_THRESHOLD", 0.66),
            congestion_gridlock_threshold=_get_float("CONGESTION_GRIDLOCK_THRESHOLD", 0.9),
            stopped_vehicle_duration_seconds=_get_int(
                "STOPPED_VEHICLE_DURATION_SECONDS", 60
            ),
            alert_cooldown_seconds=_get_int("ALERT_COOLDOWN_SECONDS", 300),
            sudden_slowdown_percent=_get_float("SUDDEN_SLOWDOWN_PERCENT", 30.0),
            sudden_slowdown_min_drop_kmh=_get_float(
                "SUDDEN_SLOWDOWN_MIN_DROP_KMH", 5.0
            ),
            http_server_host=_get("HTTP_SERVER_HOST", "0.0.0.0"),
            http_server_port=_get_int("HTTP_SERVER_PORT", 8000),
            log_level=_get("LOG_LEVEL", "INFO"),
            consumer_enabled=_get_bool("CONSUMER_ENABLED", True),
        )

    def kafka_client_config(self) -> dict:
        """Build the base kafka-python client configuration dict."""
        return {
            "bootstrap_servers": self.kafka_bootstrap_servers,
            "security_protocol": self.kafka_security_protocol,
            "sasl_mechanism": self.kafka_sasl_mechanism,
            "sasl_plain_username": self.kafka_sasl_username,
            "sasl_plain_password": self.kafka_sasl_password,
        }


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    """Return a cached Settings instance, loading from env on first call."""
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
    return _settings


def reset_settings() -> None:
    """Clear the cached settings (used by tests)."""
    global _settings
    _settings = None
