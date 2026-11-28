"""Kafka consumer for vehicle telemetry.

Key behaviours:
- SASL/SCRAM authentication from config.
- Manual offset commits ONLY after successful processing.
- Malformed records routed to the dead-letter producer.
- Reconnect with exponential backoff; runs continuously.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Callable, Optional

from kafka import KafkaConsumer
from kafka.errors import KafkaError

from .config import Settings
from .logging_config import get_logger
from .models import TelemetryEvent

logger = get_logger(__name__)


class TelemetryConsumer:
    """Continuously consumes and processes telemetry records."""

    def __init__(
        self,
        settings: Settings,
        on_event: Callable[[TelemetryEvent], None],
        on_dead_letter: Callable[[str, str, Optional[int], Optional[int]], None],
        consumer_factory: Optional[Callable[..., KafkaConsumer]] = None,
    ) -> None:
        self._settings = settings
        self._on_event = on_event
        self._on_dead_letter = on_dead_letter
        self._consumer_factory = consumer_factory or KafkaConsumer
        self._consumer: Optional[KafkaConsumer] = None
        self._stop_event = threading.Event()
        self._healthy = False
        self._last_error: Optional[str] = None
        self._lock = threading.RLock()

    # --- lifecycle -------------------------------------------------------
    def _build_consumer(self) -> KafkaConsumer:
        cfg = self._settings.kafka_client_config()
        cfg.update(
            {
                "group_id": self._settings.kafka_consumer_group_id,
                "auto_offset_reset": self._settings.kafka_auto_offset_reset,
                "enable_auto_commit": False,
                "value_deserializer": lambda v: v,
                "key_deserializer": lambda k: k,
                "consumer_timeout_ms": 1000,
            }
        )
        return self._consumer_factory(**cfg)

    def start(self) -> None:
        """Run the consumer loop until stop() is called."""
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                self._consumer = self._build_consumer()
                self._consumer.subscribe([self._settings.kafka_telemetry_topic])
                with self._lock:
                    self._healthy = True
                    self._last_error = None
                logger.info(
                    "consumer started",
                    extra={"extra_fields": {"topic": self._settings.kafka_telemetry_topic}},
                )
                backoff = 1.0
                self._consume_loop()
            except KafkaError as exc:
                with self._lock:
                    self._healthy = False
                    self._last_error = str(exc)
                logger.error(
                    "kafka error, reconnecting",
                    extra={"extra_fields": {"error": str(exc), "backoff": backoff}},
                )
                self._safe_close()
                if self._stop_event.wait(backoff):
                    break
                backoff = min(backoff * 2, 30.0)
            except Exception as exc:  # pragma: no cover - defensive
                with self._lock:
                    self._healthy = False
                    self._last_error = str(exc)
                logger.error(
                    "unexpected consumer error",
                    extra={"extra_fields": {"error": str(exc)}},
                )
                self._safe_close()
                if self._stop_event.wait(backoff):
                    break
                backoff = min(backoff * 2, 30.0)
        self._safe_close()
        with self._lock:
            self._healthy = False

    def _consume_loop(self) -> None:
        assert self._consumer is not None
        while not self._stop_event.is_set():
            try:
                records = self._consumer.poll(timeout_ms=1000)
            except KafkaError as exc:
                # Bubble up to reconnect logic.
                raise exc

            if not records:
                continue

            for _tp, messages in records.items():
                for message in messages:
                    self._handle_message(message)

    def _handle_message(self, message) -> None:
        """Process one record; commit its offset only after processing succeeds."""
        partition = getattr(message, "partition", None)
        offset = getattr(message, "offset", None)
        raw = getattr(message, "value", None)

        try:
            payload = self._decode(raw)
            event = TelemetryEvent.model_validate(payload)
        except Exception as exc:
            logger.warning(
                "malformed record -> DLT",
                extra={
                    "extra_fields": {
                        "partition": partition,
                        "offset": offset,
                        "error": str(exc),
                    }
                },
            )
            try:
                self._on_dead_letter(str(exc), self._as_text(raw), partition, offset)
            except Exception as dl_exc:  # pragma: no cover - defensive
                logger.error(
                    "dead-letter publish failed",
                    extra={"extra_fields": {"error": str(dl_exc)}},
                )
            # Commit past the poison message so the consumer is not stuck.
            self._commit(message)
            return

        try:
            self._on_event(event)
        except Exception as exc:
            with self._lock:
                self._healthy = False
                self._last_error = str(exc)
            logger.error(
                "telemetry processing failed; offset not committed",
                extra={"extra_fields": {"partition": partition, "offset": offset, "error": str(exc)}},
            )
            raise

        self._commit(message)

    @staticmethod
    def _decode(raw) -> dict:
        if raw is None:
            raise ValueError("empty message value")
        if isinstance(raw, (bytes, bytearray)):
            text = raw.decode("utf-8")
        else:
            text = str(raw)
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("telemetry payload must be a JSON object")
        return data

    @staticmethod
    def _as_text(raw) -> Optional[str]:
        if raw is None:
            return None
        if isinstance(raw, (bytes, bytearray)):
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return raw.hex()
        return str(raw)

    def _commit(self, message) -> None:
        if self._consumer is None:
            return
        try:
            from kafka.structs import OffsetAndMetadata, TopicPartition

            tp = TopicPartition(message.topic, message.partition)
            offsets = {tp: OffsetAndMetadata(message.offset + 1, "")}
            self._consumer.commit(offsets=offsets)
        except Exception as exc:
            with self._lock:
                self._healthy = False
                self._last_error = str(exc)
            logger.error(
                "offset commit failed",
                extra={"extra_fields": {"error": str(exc)}},
            )
            raise

    def stop(self) -> None:
        self._stop_event.set()

    def _safe_close(self) -> None:
        if self._consumer is not None:
            try:
                self._consumer.close()
            except Exception:  # pragma: no cover - defensive
                pass
            self._consumer = None

    # --- health ----------------------------------------------------------
    def is_healthy(self) -> bool:
        with self._lock:
            return self._healthy

    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error
