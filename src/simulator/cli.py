"""Command-line entry point for the standalone telemetry simulator."""
from __future__ import annotations

import argparse
import math
import os
import threading
import time
from pathlib import Path
from typing import Optional, Protocol, Sequence

from dotenv import load_dotenv

from .publisher import KafkaTelemetryPublisher
from .simulation import DEFAULT_MOVEMENT_MULTIPLIER, VehicleSimulator


class _Simulator(Protocol):
    def step(self, interval_seconds: float) -> list[dict]: ...


class _Publisher(Protocol):
    def publish(self, event: dict, stop_event: threading.Event) -> bool: ...


def _vehicle_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("vehicle count must be an integer") from exc
    if not 50 <= count <= 100:
        raise argparse.ArgumentTypeError("vehicle count must be between 50 and 100")
    return count


def _positive_interval(value: str) -> float:
    try:
        interval = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("publishing interval must be a number") from exc
    if not math.isfinite(interval) or interval <= 0:
        raise argparse.ArgumentTypeError(
            "publishing interval must be a finite positive number"
        )
    return interval


def _positive_multiplier(value: str) -> float:
    try:
        multiplier = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("movement multiplier must be a number") from exc
    if not math.isfinite(multiplier) or multiplier <= 0:
        raise argparse.ArgumentTypeError(
            "movement multiplier must be a finite positive number"
        )
    return multiplier


def _publish_loop(
    simulator: _Simulator,
    publisher: _Publisher,
    interval_seconds: float,
    stop_event: threading.Event,
) -> None:
    last_tick_at = time.monotonic() - interval_seconds
    next_tick_at = last_tick_at + interval_seconds
    while not stop_event.is_set():
        tick_started_at = time.monotonic()
        elapsed_seconds = tick_started_at - last_tick_at
        last_tick_at = tick_started_at
        for event in simulator.step(elapsed_seconds):
            if not publisher.publish(event, stop_event):
                return
        next_tick_at += interval_seconds
        remaining_seconds = next_tick_at - time.monotonic()
        if remaining_seconds <= 0:
            next_tick_at = time.monotonic()
        elif stop_event.wait(remaining_seconds):
            return


def main(argv: Optional[Sequence[str]] = None) -> int:
    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(dotenv_path=project_root / ".env", override=False)

    parser = argparse.ArgumentParser(
        description="Continuously publish synthetic Mumbai vehicle telemetry."
    )
    parser.add_argument(
        "--vehicles",
        type=_vehicle_count,
        default=os.environ.get("SIMULATOR_VEHICLE_COUNT", "75"),
        help="number of synthetic vehicles (50-100; default: 75)",
    )
    parser.add_argument(
        "--interval",
        type=_positive_interval,
        default=os.environ.get("SIMULATOR_PUBLISH_INTERVAL_SECONDS", "1.0"),
        help="seconds between fleet updates (default: 1.0)",
    )
    parser.add_argument(
        "--movement-multiplier",
        type=_positive_multiplier,
        default=os.environ.get(
            "SIMULATOR_MOVEMENT_MULTIPLIER", str(DEFAULT_MOVEMENT_MULTIPLIER)
        ),
        help="scales target vehicle speeds before realistic road/type caps "
        f"(default: {DEFAULT_MOVEMENT_MULTIPLIER}x)",
    )
    args = parser.parse_args(argv)

    from ..config import get_settings
    from ..logging_config import configure_logging, get_logger

    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger(__name__)
    simulator = VehicleSimulator(
        args.vehicles, movement_multiplier=args.movement_multiplier
    )
    publisher = KafkaTelemetryPublisher(settings)
    stop_event = threading.Event()

    logger.info(
        "starting vehicle telemetry simulator",
        extra={
            "extra_fields": {
                "vehicle_count": args.vehicles,
                "interval_seconds": args.interval,
                "movement_multiplier": args.movement_multiplier,
                "topic": settings.kafka_telemetry_topic,
            }
        },
    )
    try:
        _publish_loop(simulator, publisher, args.interval, stop_event)
    except KeyboardInterrupt:
        logger.info("shutdown requested")
    finally:
        stop_event.set()
        publisher.close()
        logger.info("vehicle telemetry simulator stopped")
    return 0
