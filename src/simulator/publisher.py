"""Resilient Kafka publisher for synthetic telemetry events."""
from __future__ import annotations

import json
import threading
from typing import Callable, Optional

from kafka import KafkaProducer
from kafka.errors import KafkaError

from ..config import Settings
from ..logging_config import get_logger

logger = get_logger(__name__)


class KafkaTelemetryPublisher:
    """Publish telemetry to the configured input topic and reconnect on errors."""

    def __init__(
        self,
        settings: Settings,
        producer_factory: Optional[Callable[..., KafkaProducer]] = None,
        initial_backoff_seconds: float = 1.0,
        maximum_backoff_seconds: float = 30.0,
    ) -> None:
        if initial_backoff_seconds <= 0 or maximum_backoff_seconds <= 0:
            raise ValueError("Kafka reconnect backoff values must be positive")
        self._settings = settings
        self._producer_factory = producer_factory or KafkaProducer
        self._initial_backoff_seconds = initial_backoff_seconds
        self._maximum_backoff_seconds = maximum_backoff_seconds
        self._backoff_seconds = initial_backoff_seconds
        self._producer: Optional[KafkaProducer] = None
        self._lock = threading.RLock()

    def _build_producer(self) -> KafkaProducer:
        config = self._settings.kafka_client_config()
        config.update(
            {
                "value_serializer": lambda value: json.dumps(value).encode("utf-8"),
                "key_serializer": lambda key: key.encode("utf-8"),
                "acks": "all",
                "retries": 3,
                "linger_ms": 50,
            }
        )
        return self._producer_factory(**config)

    def publish(self, event: dict, stop_event: threading.Event) -> bool:
        """Publish one event, retrying safely until delivery or shutdown."""
        while not stop_event.is_set():
            try:
                with self._lock:
                    if self._producer is None:
                        self._producer = self._build_producer()
                    producer = self._producer
                producer.send(
                    self._settings.kafka_telemetry_topic,
                    key=event["vehicle_id"],
                    value=event,
                ).get(timeout=30)
                self._backoff_seconds = self._initial_backoff_seconds
                return True
            except KafkaError as exc:
                self._discard_producer()
                logger.warning(
                    "telemetry publish failed; reconnecting",
                    extra={
                        "extra_fields": {
                            "topic": self._settings.kafka_telemetry_topic,
                            "error_type": type(exc).__name__,
                            "backoff_seconds": self._backoff_seconds,
                        }
                    },
                )
                if stop_event.wait(self._backoff_seconds):
                    return False
                self._backoff_seconds = min(
                    self._backoff_seconds * 2, self._maximum_backoff_seconds
                )
        return False

    def _discard_producer(self) -> None:
        with self._lock:
            producer = self._producer
            self._producer = None
        if producer is not None:
            try:
                producer.close(timeout=10)
            except Exception:
                logger.warning("failed producer closed with an error")

    def close(self) -> None:
        """Flush pending records and close the producer during shutdown."""
        with self._lock:
            producer = self._producer
            self._producer = None
        if producer is None:
            return
        try:
            producer.flush(timeout=10)
        except Exception as exc:
            logger.warning(
                "telemetry producer flush failed",
                extra={"extra_fields": {"error_type": type(exc).__name__}},
            )
        try:
            producer.close(timeout=10)
        except Exception as exc:
            logger.warning(
                "telemetry producer close failed",
                extra={"extra_fields": {"error_type": type(exc).__name__}},
            )
