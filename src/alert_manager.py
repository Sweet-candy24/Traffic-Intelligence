"""In-memory traffic alert detection and lifecycle management."""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple
from uuid import uuid4

from .config import Settings
from .models import (
    AlertSeverity,
    AlertStatus,
    AlertType,
    CongestionLevel,
    TelemetryEvent,
    TrafficAlert,
    VehicleSnapshot,
    ZoneMetrics,
)

AlertKey = Tuple[AlertType, str]


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class AlertManager:
    """Detects traffic conditions and retains their alert lifecycle in memory."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._alerts: Dict[str, TrafficAlert] = {}
        self._active_by_key: Dict[AlertKey, str] = {}
        self._last_alerted_at: Dict[AlertKey, datetime] = {}
        self._stopped_since: Dict[str, datetime] = {}
        self._previous_zone_speeds: Dict[str, float] = {}
        self._slowdown_references: Dict[str, float] = {}

    def observe_telemetry(
        self, event: TelemetryEvent, now: Optional[datetime] = None
    ) -> None:
        """Track the start of continuous stopped conditions from accepted events."""
        observed_at = _utc(now or datetime.now(timezone.utc))
        with self._lock:
            if event.speed_kmh <= self._settings.stopped_speed_threshold_kmh:
                self._stopped_since.setdefault(event.vehicle_id, observed_at)
            else:
                self._stopped_since.pop(event.vehicle_id, None)

    def evaluate(
        self,
        zones: Iterable[ZoneMetrics],
        vehicles: Iterable[VehicleSnapshot],
        now: Optional[datetime] = None,
    ) -> List[TrafficAlert]:
        """Evaluate current metrics and return alert records changed this pass."""
        evaluated_at = _utc(now or datetime.now(timezone.utc))
        with self._lock:
            changed: List[TrafficAlert] = []
            zone_list = list(zones)
            vehicle_list = list(vehicles)

            self._evaluate_congestion(zone_list, evaluated_at, changed)
            self._evaluate_slowdowns(zone_list, evaluated_at, changed)
            self._evaluate_stopped_vehicles(vehicle_list, evaluated_at, changed)
            return changed

    def list_alerts(
        self,
        status: Optional[AlertStatus] = None,
        severity: Optional[AlertSeverity] = None,
    ) -> List[TrafficAlert]:
        with self._lock:
            alerts = (
                alert
                for alert in self._alerts.values()
                if (status is None or alert.status == status)
                and (severity is None or alert.severity == severity)
            )
            return sorted(alerts, key=lambda alert: alert.created_at, reverse=True)

    def counts(self) -> dict:
        with self._lock:
            active = [
                alert
                for alert in self._alerts.values()
                if alert.status == AlertStatus.ACTIVE
            ]
            resolved_count = len(self._alerts) - len(active)
            return {
                "total": len(self._alerts),
                "active": len(active),
                "resolved": resolved_count,
                "by_severity": {
                    severity.value: sum(1 for alert in active if alert.severity == severity)
                    for severity in AlertSeverity
                },
            }

    def _evaluate_congestion(
        self,
        zones: List[ZoneMetrics],
        now: datetime,
        changed: List[TrafficAlert],
    ) -> None:
        seen_zones = set()
        for zone in zones:
            zone_id = zone.zone_id
            seen_zones.add(zone_id)
            key = (AlertType.CONGESTION, zone_id)
            if zone.congestion_level in (CongestionLevel.HEAVY, CongestionLevel.GRIDLOCK):
                gridlock = zone.congestion_level == CongestionLevel.GRIDLOCK
                alert = self._upsert_active(
                    key,
                    severity=AlertSeverity.CRITICAL if gridlock else AlertSeverity.WARNING,
                    title="Gridlock detected" if gridlock else "Heavy congestion detected",
                    description=(
                        f"Zone {zone_id} entered {zone.congestion_level.value} traffic."
                    ),
                    zone_id=zone_id,
                    vehicle_id=None,
                    now=now,
                )
                if alert is not None:
                    changed.append(alert)
            else:
                self._resolve(key, changed)

        for key in list(self._active_by_key):
            if key[0] == AlertType.CONGESTION and key[1] not in seen_zones:
                self._resolve(key, changed)

    def _evaluate_slowdowns(
        self,
        zones: List[ZoneMetrics],
        now: datetime,
        changed: List[TrafficAlert],
    ) -> None:
        seen_zones = set()
        percent_drop = self._settings.sudden_slowdown_percent / 100
        for zone in zones:
            zone_id = zone.zone_id
            speed = zone.average_speed_kmh
            seen_zones.add(zone_id)
            key = (AlertType.SUDDEN_SLOWDOWN, zone_id)
            active_alert_id = self._active_by_key.get(key)
            if active_alert_id is not None:
                reference_speed = self._slowdown_references[zone_id]
                if speed >= reference_speed * 0.9:
                    self._resolve(key, changed)
                    self._slowdown_references.pop(zone_id, None)
                self._previous_zone_speeds[zone_id] = speed
                continue

            previous_speed = self._previous_zone_speeds.get(zone_id)
            if previous_speed is not None and previous_speed > self._settings.stopped_speed_threshold_kmh:
                required_drop = max(
                    previous_speed * percent_drop,
                    self._settings.sudden_slowdown_min_drop_kmh,
                )
                if previous_speed - speed >= required_drop:
                    alert = self._upsert_active(
                        key,
                        severity=AlertSeverity.WARNING,
                        title="Sudden slowdown detected",
                        description=(
                            f"Average speed in zone {zone_id} dropped from "
                            f"{previous_speed:.1f} to {speed:.1f} km/h."
                        ),
                        zone_id=zone_id,
                        vehicle_id=None,
                        now=now,
                    )
                    if alert is not None:
                        self._slowdown_references[zone_id] = previous_speed
                        changed.append(alert)
            self._previous_zone_speeds[zone_id] = speed

        for key in list(self._active_by_key):
            if key[0] == AlertType.SUDDEN_SLOWDOWN and key[1] not in seen_zones:
                self._resolve(key, changed)
                self._slowdown_references.pop(key[1], None)
        for zone_id in list(self._previous_zone_speeds):
            if zone_id not in seen_zones:
                self._previous_zone_speeds.pop(zone_id, None)

    def _evaluate_stopped_vehicles(
        self,
        vehicles: List[VehicleSnapshot],
        now: datetime,
        changed: List[TrafficAlert],
    ) -> None:
        stopped_ids = set()
        for vehicle in vehicles:
            if vehicle.speed_kmh > self._settings.stopped_speed_threshold_kmh:
                self._stopped_since.pop(vehicle.vehicle_id, None)
                continue

            vehicle_id = vehicle.vehicle_id
            stopped_ids.add(vehicle_id)
            stopped_since = self._stopped_since.setdefault(
                vehicle_id, _utc(vehicle.received_at)
            )
            if (now - stopped_since).total_seconds() < self._settings.stopped_vehicle_duration_seconds:
                continue

            key = (AlertType.STOPPED_VEHICLE, vehicle_id)
            alert = self._upsert_active(
                key,
                severity=AlertSeverity.WARNING,
                title="Vehicle stopped",
                description=(
                    f"Vehicle {vehicle_id} has remained at or below "
                    f"{self._settings.stopped_speed_threshold_kmh:.1f} km/h "
                    f"for at least {self._settings.stopped_vehicle_duration_seconds} seconds."
                ),
                zone_id=vehicle.zone_id,
                vehicle_id=vehicle_id,
                now=now,
            )
            if alert is not None:
                changed.append(alert)

        for vehicle_id in list(self._stopped_since):
            if vehicle_id not in stopped_ids:
                self._stopped_since.pop(vehicle_id, None)
        for key in list(self._active_by_key):
            if key[0] == AlertType.STOPPED_VEHICLE and key[1] not in stopped_ids:
                self._resolve(key, changed)

    def _upsert_active(
        self,
        key: AlertKey,
        *,
        severity: AlertSeverity,
        title: str,
        description: str,
        zone_id: Optional[str],
        vehicle_id: Optional[str],
        now: datetime,
    ) -> Optional[TrafficAlert]:
        alert_id = self._active_by_key.get(key)
        if alert_id is not None:
            current = self._alerts[alert_id]
            updated = current.model_copy(
                update={
                    "severity": severity,
                    "title": title,
                    "description": description,
                    "zone_id": zone_id,
                    "vehicle_id": vehicle_id,
                }
            )
            if updated == current:
                return None
            self._alerts[alert_id] = updated
            return updated

        last_alerted = self._last_alerted_at.get(key)
        if last_alerted is not None and (
            now - last_alerted
        ).total_seconds() < self._settings.alert_cooldown_seconds:
            return None

        alert = TrafficAlert(
            alert_id=str(uuid4()),
            alert_type=key[0],
            severity=severity,
            title=title,
            description=description,
            zone_id=zone_id,
            vehicle_id=vehicle_id,
            created_at=now,
            status=AlertStatus.ACTIVE,
        )
        self._alerts[alert.alert_id] = alert
        self._active_by_key[key] = alert.alert_id
        self._last_alerted_at[key] = now
        return alert

    def _resolve(self, key: AlertKey, changed: List[TrafficAlert]) -> None:
        alert_id = self._active_by_key.pop(key, None)
        if alert_id is None:
            return
        resolved = self._alerts[alert_id].model_copy(
            update={"status": AlertStatus.RESOLVED}
        )
        self._alerts[alert_id] = resolved
        changed.append(resolved)
