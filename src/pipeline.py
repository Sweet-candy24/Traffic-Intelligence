"""Pipeline: wires consumer -> state store -> metrics engine -> publishers/bus.

Runs the consumer in a background thread and periodically publishes results
and broadcasts to the in-process event bus.
"""
from __future__ import annotations

import signal
import threading
from datetime import datetime, timezone
from typing import List, Optional

from .alert_manager import AlertManager
from .bus import EventBus
from .config import Settings
from .kafka_consumer import TelemetryConsumer
from .kafka_producer import DeadLetterPublisher, ResultsPublisher
from .logging_config import get_logger
from .metrics_engine import MetricsEngine
from .models import PredictionEnvelope, ResultsEnvelope, TelemetryEvent, ZoneMetrics
from .prediction_evaluator import PredictionEvaluator
from .prediction_engine import CongestionPredictor, PredictionEngine
from .state_store import StateStore

logger = get_logger(__name__)


class Pipeline:
    """Owns the consumer thread, metrics engine, and publishing loop."""

    def __init__(
        self,
        settings: Settings,
        store: Optional[StateStore] = None,
        bus: Optional[EventBus] = None,
        results_publisher: Optional[ResultsPublisher] = None,
        dlt_publisher: Optional[DeadLetterPublisher] = None,
        consumer: Optional[TelemetryConsumer] = None,
        prediction_engine: Optional[CongestionPredictor] = None,
    ) -> None:
        self._settings = settings
        self.store = store or StateStore(stale_seconds=settings.vehicle_stale_seconds)
        self.bus = bus or EventBus()
        self.results_publisher = results_publisher or ResultsPublisher(settings)
        self.dlt_publisher = dlt_publisher or DeadLetterPublisher(settings)
        self.engine = MetricsEngine(self.store, settings)
        self.prediction_engine = prediction_engine or PredictionEngine(settings)
        self.prediction_evaluator = PredictionEvaluator()
        self.alerts = AlertManager(settings)
        self._consumer = consumer or TelemetryConsumer(
            settings,
            on_event=self.process_event,
            on_dead_letter=self._on_dead_letter,
        )
        self._consumer_thread: Optional[threading.Thread] = None
        self._publisher_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._latest: Optional[ResultsEnvelope] = None
        self._latest_predictions: Optional[PredictionEnvelope] = None
        self._latest_lock = threading.RLock()
        self._processed_count = 0
        self._count_lock = threading.RLock()

    # --- event handling --------------------------------------------------
    def process_event(
        self, event: TelemetryEvent, now: Optional[datetime] = None
    ) -> None:
        """Apply a validated telemetry event to the state store."""
        updated = self.store.update(event, now)
        if updated:
            self.alerts.observe_telemetry(event, now)
            with self._count_lock:
                self._processed_count += 1

    def _on_dead_letter(
        self,
        error: str,
        raw_payload: Optional[str],
        partition: Optional[int],
        offset: Optional[int],
    ) -> None:
        self.dlt_publisher.publish(
            error=error,
            raw_payload=raw_payload,
            source_topic=self._settings.kafka_telemetry_topic,
            source_partition=partition,
            source_offset=offset,
        )

    # --- metrics ---------------------------------------------------------
    def build_envelope(self, now: Optional[datetime] = None) -> ResultsEnvelope:
        now = now or datetime.now(timezone.utc)
        summary = self.engine.compute_summary(now)
        zones = self.engine.compute_zones(now)
        envelope = ResultsEnvelope(generated_at=now, summary=summary, zones=zones)
        changed_alerts = self.alerts.evaluate(zones, self.store.snapshot(now), now)
        for alert in changed_alerts:
            self.bus.publish(
                {
                    "event_type": "traffic.alert",
                    "alert": alert.model_dump(mode="json"),
                }
            )
        with self._latest_lock:
            self._latest = envelope
        return envelope

    def latest(self) -> Optional[ResultsEnvelope]:
        with self._latest_lock:
            return self._latest

    def build_prediction_envelope(
        self,
        now: Optional[datetime] = None,
        *,
        zones: Optional[List[ZoneMetrics]] = None,
        observe: bool = False,
    ) -> PredictionEnvelope:
        now = now or datetime.now(timezone.utc)
        current_zones = zones if zones is not None else self.engine.compute_zones(now)
        if observe:
            self.prediction_engine.observe(current_zones, now)
        envelope = self.prediction_engine.predict(current_zones, now)
        with self._latest_lock:
            self._latest_predictions = envelope
        return envelope

    def latest_predictions(self) -> Optional[PredictionEnvelope]:
        with self._latest_lock:
            return self._latest_predictions

    def processed_count(self) -> int:
        with self._count_lock:
            return self._processed_count

    # --- publishing loop -------------------------------------------------
    def _publish_loop(self) -> None:
        interval = self._settings.kafka_results_publish_interval_seconds
        while not self._stop_event.wait(interval):
            try:
                self.store.expire_stale()
                envelope = self.build_envelope()
                self.prediction_evaluator.observe(
                    envelope.zones, envelope.generated_at
                )
                predictions = self.build_prediction_envelope(
                    envelope.generated_at, zones=envelope.zones, observe=True
                )
                self.prediction_evaluator.record_forecasts(predictions)
                # Publishing failures are non-fatal.
                self.results_publisher.publish(envelope.summary, envelope.zones)
                self.bus.publish(envelope.model_dump(mode="json"))
                self.bus.publish(predictions.model_dump(mode="json"))
            except Exception as exc:  # pragma: no cover - defensive
                logger.error(
                    "publish loop error (non-fatal)",
                    extra={"extra_fields": {"error": str(exc)}},
                )

    # --- lifecycle -------------------------------------------------------
    def start(self) -> None:
        if self._settings.consumer_enabled:
            self._consumer_thread = threading.Thread(
                target=self._consumer.start, name="telemetry-consumer", daemon=True
            )
            self._consumer_thread.start()
        else:
            logger.info("consumer disabled via CONSUMER_ENABLED=false")
        self._publisher_thread = threading.Thread(
            target=self._publish_loop, name="results-publisher", daemon=True
        )
        self._publisher_thread.start()

    def stop(self) -> None:
        logger.info("stopping pipeline")
        self._stop_event.set()
        self._consumer.stop()
        if self._consumer_thread is not None:
            self._consumer_thread.join(timeout=10)
        if self._publisher_thread is not None:
            self._publisher_thread.join(timeout=5)
        self.results_publisher.close()
        self.dlt_publisher.close()
        logger.info("pipeline stopped")

    def install_signal_handlers(self) -> None:
        """Install SIGTERM/SIGINT handlers for graceful shutdown."""

        def _handler(signum, _frame):
            logger.info(
                "signal received, shutting down",
                extra={"extra_fields": {"signal": signum}},
            )
            self.stop()

        signal.signal(signal.SIGTERM, _handler)
        signal.signal(signal.SIGINT, _handler)
