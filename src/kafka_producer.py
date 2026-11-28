"""Kafka producers: results publisher and dead-letter publisher.

Both are designed so that publishing failures are non-fatal and never block
input offset commits.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Callable, List, Optional

from kafka import KafkaProducer
from kafka.errors import KafkaError

from .config import Settings
from .logging_config import get_logger
from .models import (
    DeadLetterRecord,
    ResultsEnvelope,
    SummaryMetrics,
    ZoneMetrics,
    build_dead_letter,
)

logger = get_logger(__name__)


def _json_serial(obj):
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serialisable")


class _BaseProducer:
    """Shared producer plumbing with a factory hook for testing."""

    def __init__(
        self,
        settings: Settings,
        producer_factory: Optional[Callable[..., KafkaProducer]] = None,
    ) -> None:
        self._settings = settings
        self._producer_factory = producer_factory or KafkaProducer
        self._producer: Optional[KafkaProducer] = None
        self._lock = threading.RLock()
        self._last_error: Optional[str] = None

    def _build(self) -> KafkaProducer:
        cfg = self._settings.kafka_client_config()
        cfg.update(
            {
                "value_serializer": lambda v: json.dumps(v, default=_json_serial).encode("utf-8"),
                "key_serializer": lambda k: k.encode("utf-8") if isinstance(k, str) else k,
                "acks": "all",
                "retries": 3,
                "linger_ms": 50,
            }
        )
        return self._producer_factory(**cfg)

    def _ensure_producer(self) -> KafkaProducer:
        with self._lock:
            if self._producer is None:
                self._producer = self._build()
            return self._producer

    def _send(self, topic: str, key: Optional[str], payload: dict) -> bool:
        """Send a payload; return True on success, False on any failure."""
        try:
            producer = self._ensure_producer()
            producer.send(topic, key=key, value=payload)
            return True
        except KafkaError as exc:
            self._last_error = str(exc)
            logger.error(
                "publish failed (non-fatal)",
                extra={"extra_fields": {"topic": topic, "error": str(exc)}},
            )
            return False
        except Exception as exc:  # pragma: no cover - defensive
            self._last_error = str(exc)
            logger.error(
                "publish failed (non-fatal)",
                extra={"extra_fields": {"topic": topic, "error": str(exc)}},
            )
            return False

    def flush(self, timeout: Optional[float] = None) -> None:
        with self._lock:
            if self._producer is not None:
                try:
                    if timeout is not None:
                        self._producer.flush(timeout=timeout)
                    else:
                        self._producer.flush()
                except Exception:  # pragma: no cover - defensive
                    pass

    def close(self) -> None:
        with self._lock:
            if self._producer is not None:
                try:
                    self._producer.flush()
                    self._producer.close()
                except Exception:  # pragma: no cover - defensive
                    pass
                self._producer = None

    def last_error(self) -> Optional[str]:
        return self._last_error


class ResultsPublisher(_BaseProducer):
    """Publishes aggregated metrics to the results topic."""

    def publish(self, summary: SummaryMetrics, zones: List[ZoneMetrics]) -> bool:
        envelope = ResultsEnvelope(
            generated_at=datetime.now(timezone.utc),
            summary=summary,
            zones=zones,
        )
        payload = json.loads(json.dumps(envelope.model_dump(), default=_json_serial))
        key = summary.congestion_level.value if summary.congestion_level else None
        return self._send(self._settings.kafka_results_topic, key, payload)


class DeadLetterPublisher(_BaseProducer):
    """Publishes permanently unprocessable messages to the DLT topic."""

    def publish(
        self,
        *,
        error: str,
        raw_payload: Optional[str],
        source_topic: Optional[str] = None,
        source_partition: Optional[int] = None,
        source_offset: Optional[int] = None,
    ) -> bool:
        record: DeadLetterRecord = build_dead_letter(
            source_topic=source_topic or self._settings.kafka_telemetry_topic,
            error=error,
            raw_payload=raw_payload,
            source_partition=source_partition,
            source_offset=source_offset,
        )
        payload = json.loads(json.dumps(record.model_dump(), default=_json_serial))
        return self._send(self._settings.kafka_dlt_topic, None, payload)
