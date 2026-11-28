"""Traffic metrics engine: computes aggregates and congestion classification."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

from .config import Settings
from .models import (
    CongestionLevel,
    SummaryMetrics,
    VehicleSnapshot,
    ZoneMetrics,
)
from .state_store import StateStore


def classify_congestion(index: float, settings: Settings) -> CongestionLevel:
    """Map a congestion index (0..1+) to a congestion level."""
    if index < 0:
        return CongestionLevel.UNKNOWN
    if index >= settings.congestion_gridlock_threshold:
        return CongestionLevel.GRIDLOCK
    if index >= settings.congestion_heavy_threshold:
        return CongestionLevel.HEAVY
    if index >= settings.congestion_moderate_threshold:
        return CongestionLevel.MODERATE
    return CongestionLevel.FREE_FLOW


def _congestion_index(
    avg_speed_kmh: float, density: float, stopped_vehicles: int, count: int
) -> float:
    """Compute a 0..1 congestion index.

    Combines the speed deficit (slower -> more congested) with the density
    ratio and the fraction of stopped vehicles, capped at 1.0.
    """
    if count == 0:
        return 0.0
    # Speed factor: 0 at/above free-flow reference (60 km/h), 1 at 0 km/h.
    free_flow_reference = 60.0
    speed_factor = max(0.0, min(1.0, 1.0 - (avg_speed_kmh / free_flow_reference)))
    # Density factor: 20 vehicles/km2 assumed as saturation.
    saturation_density = 20.0
    density_factor = max(0.0, min(1.0, density / saturation_density))
    stopped_factor = stopped_vehicles / count
    index = 0.5 * speed_factor + 0.3 * density_factor + 0.2 * stopped_factor
    return max(0.0, min(1.0, index))


class MetricsEngine:
    """Derives traffic metrics from the state store."""

    def __init__(self, store: StateStore, settings: Settings) -> None:
        self._store = store
        self._settings = settings

    def _is_active(self, snap: VehicleSnapshot) -> bool:
        return snap.speed_kmh > self._settings.stopped_speed_threshold_kmh

    def compute_summary(
        self, now: Optional[datetime] = None
    ) -> SummaryMetrics:
        now = now or datetime.now(timezone.utc)
        snapshots = self._store.snapshot(now)
        total = len(snapshots)
        if total == 0:
            return SummaryMetrics(
                window_seconds=self._settings.rolling_window_seconds,
                congestion_level=CongestionLevel.UNKNOWN,
            )

        active = sum(1 for s in snapshots if self._is_active(s))
        stopped = total - active
        avg_speed = sum(s.speed_kmh for s in snapshots) / total
        density = total / self._settings.density_area_km2
        index = _congestion_index(avg_speed, density, stopped, total)
        return SummaryMetrics(
            total_vehicles=total,
            active_vehicles=active,
            stopped_vehicles=stopped,
            average_speed_kmh=round(avg_speed, 2),
            vehicle_density=round(density, 4),
            congestion_index=round(index, 4),
            congestion_level=classify_congestion(index, self._settings),
            window_seconds=self._settings.rolling_window_seconds,
        )

    def compute_zones(self, now: Optional[datetime] = None) -> List[ZoneMetrics]:
        now = now or datetime.now(timezone.utc)
        snapshots = self._store.snapshot(now)
        grouped: Dict[str, List[VehicleSnapshot]] = {}
        for snap in snapshots:
            grouped.setdefault(snap.zone_id, []).append(snap)

        zones: List[ZoneMetrics] = []
        for zone_id, members in sorted(grouped.items()):
            count = len(members)
            active = sum(1 for s in members if self._is_active(s))
            stopped = count - active
            avg_speed = sum(s.speed_kmh for s in members) / count
            density = count / self._settings.density_area_km2
            index = _congestion_index(avg_speed, density, stopped, count)
            zones.append(
                ZoneMetrics(
                    zone_id=zone_id,
                    vehicle_count=count,
                    active_vehicles=active,
                    stopped_vehicles=stopped,
                    average_speed_kmh=round(avg_speed, 2),
                    density=round(density, 4),
                    congestion_index=round(index, 4),
                    congestion_level=classify_congestion(index, self._settings),
                )
            )
        return zones
