"""Thread-safe rolling-window state store for vehicle telemetry.

Key guarantees:
- Duplicate / out-of-order updates for the same vehicle never inflate counts
  (a newer event_time replaces the previous snapshot; an older one is ignored).
- Stale vehicles are expired based on a configurable window.
- All mutations are guarded by a re-entrant lock.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from .models import TelemetryEvent, VehicleSnapshot


class StateStore:
    """In-memory, thread-safe store of the latest vehicle snapshots."""

    def __init__(self, stale_seconds: int = 300) -> None:
        self._stale_seconds = int(stale_seconds)
        self._lock = threading.RLock()
        self._vehicles: Dict[str, VehicleSnapshot] = {}

    @property
    def stale_seconds(self) -> int:
        return self._stale_seconds

    def update(self, event: TelemetryEvent, now: Optional[datetime] = None) -> bool:
        """Apply a telemetry event.

        Returns True if the store was updated, False if the event was a
        duplicate/stale update for that vehicle.
        """
        now = now or datetime.now(timezone.utc)
        with self._lock:
            existing = self._vehicles.get(event.vehicle_id)
            if existing is not None and existing.event_time >= event.event_time:
                # Older or equal timestamp -> ignore to avoid inflating counts.
                return False
            self._vehicles[event.vehicle_id] = VehicleSnapshot(
                vehicle_id=event.vehicle_id,
                vehicle_type=event.vehicle_type,
                latitude=event.latitude,
                longitude=event.longitude,
                speed_kmh=event.speed_kmh,
                zone_id=event.zone_id,
                event_time=event.event_time,
                received_at=now,
            )
            return True

    def expire_stale(self, now: Optional[datetime] = None) -> int:
        """Remove vehicles whose last event is older than the stale window.

        Returns the number of expired vehicles.
        """
        now = now or datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=self._stale_seconds)
        with self._lock:
            stale_ids = [
                vid
                for vid, snap in self._vehicles.items()
                if snap.event_time < cutoff
            ]
            for vid in stale_ids:
                self._vehicles.pop(vid, None)
            return len(stale_ids)

    def snapshot(self, now: Optional[datetime] = None) -> List[VehicleSnapshot]:
        """Return a copy of all non-stale vehicle snapshots."""
        now = now or datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=self._stale_seconds)
        with self._lock:
            return [
                snap for snap in self._vehicles.values() if snap.event_time >= cutoff
            ]

    def get(self, vehicle_id: str) -> Optional[VehicleSnapshot]:
        with self._lock:
            return self._vehicles.get(vehicle_id)

    def count(self) -> int:
        with self._lock:
            return len(self._vehicles)

    def clear(self) -> None:
        with self._lock:
            self._vehicles.clear()
