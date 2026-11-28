"""Synthetic Mumbai vehicle, movement, and traffic-condition simulation."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from ..logging_config import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class Waypoint:
    latitude: float
    longitude: float
    zone_id: str
    speed_limit_kmh: float


@dataclass(frozen=True)
class Route:
    name: str
    waypoints: Tuple[Waypoint, ...]


ROUTES = (
    Route(
        "western-corridor",
        (
            Waypoint(19.0544, 72.8402, "bandra", 40),
            Waypoint(19.0810, 72.8410, "santacruz", 45),
            Waypoint(19.1197, 72.8464, "andheri", 50),
            Waypoint(19.1663, 72.8526, "goregaon", 45),
            Waypoint(19.1197, 72.8464, "andheri", 50),
            Waypoint(19.0810, 72.8410, "santacruz", 45),
        ),
    ),
    Route(
        "central-corridor",
        (
            Waypoint(19.0590, 72.8460, "bandra", 35),
            Waypoint(19.0670, 72.8670, "bkc", 40),
            Waypoint(19.0726, 72.8845, "kurla", 40),
            Waypoint(19.0430, 72.8620, "sion", 40),
            Waypoint(19.0440, 72.8550, "dharavi", 35),
        ),
    ),
    Route(
        "south-mumbai",
        (
            Waypoint(19.0178, 72.8420, "dadar", 40),
            Waypoint(19.0000, 72.8150, "worli", 45),
            Waypoint(18.9820, 72.8120, "haji-ali", 40),
            Waypoint(18.9322, 72.8264, "churchgate", 35),
            Waypoint(18.9398, 72.8355, "fort", 35),
            Waypoint(18.9750, 72.8330, "lower-parel", 40),
        ),
    ),
)

VEHICLE_SPEED_RANGES = {
    "car": (25.0, 65.0),
    "motorcycle": (30.0, 75.0),
    "bus": (15.0, 40.0),
    "truck": (15.0, 45.0),
}
DEFAULT_MOVEMENT_MULTIPLIER = 3.0
VEHICLE_TYPES = ("car", "car", "car", "car", "car", "car", "motorcycle", "motorcycle", "bus", "truck")
ACCELERATION_KMH_PER_SECOND = 3.0
DECELERATION_KMH_PER_SECOND = 8.0


class TrafficConditions:
    """Slowly changing congestion levels, independently tracked per zone."""

    def __init__(self, zones: Tuple[str, ...], rng: random.Random) -> None:
        self._rng = rng
        self._congestion: Dict[str, float] = {
            zone: rng.uniform(0.25, 0.65) for zone in zones
        }

    def advance(self) -> None:
        for zone, current in self._congestion.items():
            drift = self._rng.uniform(-0.06, 0.06) + (0.45 - current) * 0.04
            self._congestion[zone] = min(0.95, max(0.05, current + drift))

    def level(self, zone_id: str) -> float:
        return self._congestion[zone_id]


@dataclass
class Vehicle:
    """A stable simulated vehicle moving around a closed road route."""

    vehicle_id: str
    vehicle_type: str
    route: Route
    segment_index: int
    segment_progress_km: float
    speed_kmh: float
    cruise_speed_kmh: float
    movement_multiplier: float
    rng: random.Random
    stop_requested: bool = False
    stopped: bool = False
    stop_duration_seconds: float = 0.0

    def update(
        self, interval_seconds: float, traffic: TrafficConditions, simulation_tick: int
    ) -> dict:
        previous_latitude, previous_longitude, _ = self._position()
        distance_moved_km = 0.0
        if self.stopped:
            self.stop_duration_seconds -= interval_seconds
            if self.stop_duration_seconds <= 0:
                self.stopped = False
                self.stop_requested = False
        elif not self.stop_requested and self.rng.random() < min(
            interval_seconds * 0.0015, 0.05
        ):
            self.stop_requested = True
            self.stop_duration_seconds = self.rng.uniform(5.0, 20.0)

        zone = self.route.waypoints[self.segment_index]
        if self.stopped:
            self.speed_kmh = 0.0
        else:
            congestion = traffic.level(zone.zone_id)
            maximum_speed = VEHICLE_SPEED_RANGES[self.vehicle_type][1]
            speed_limit = min(maximum_speed, zone.speed_limit_kmh)
            target_speed = (
                self.cruise_speed_kmh
                * self.movement_multiplier
                * (1.0 - congestion) ** 2
                * self.rng.uniform(0.82, 1.08)
            )
            target_speed = min(target_speed, speed_limit)
            if self.stop_requested:
                target_speed = 0.0

            old_speed = self.speed_kmh
            if target_speed >= old_speed:
                speed_change = ACCELERATION_KMH_PER_SECOND * interval_seconds
                self.speed_kmh = min(target_speed, old_speed + speed_change)
            else:
                speed_change = DECELERATION_KMH_PER_SECOND * interval_seconds
                self.speed_kmh = max(target_speed, old_speed - speed_change)

            if self.stop_requested and self.speed_kmh <= 1.0:
                self.speed_kmh = 0.0
                self.stopped = True

            distance_km = (old_speed + self.speed_kmh) * 0.5 * interval_seconds / 3600
            self._advance_position(distance_km)
            distance_moved_km = distance_km

        latitude, longitude, zone_id = self._position()
        logger.debug(
            "vehicle position advanced",
            extra={
                "extra_fields": {
                    "vehicle_id": self.vehicle_id,
                    "previous_coordinates": {
                        "latitude": round(previous_latitude, 6),
                        "longitude": round(previous_longitude, 6),
                    },
                    "new_coordinates": {
                        "latitude": round(latitude, 6),
                        "longitude": round(longitude, 6),
                    },
                    "distance_moved_m": round(distance_moved_km * 1000, 2),
                    "simulation_tick": simulation_tick,
                }
            },
        )
        return {
            "vehicle_id": self.vehicle_id,
            "vehicle_type": self.vehicle_type,
            "latitude": round(latitude, 6),
            "longitude": round(longitude, 6),
            "speed_kmh": round(self.speed_kmh, 2),
            "zone_id": zone_id,
            "event_time": datetime.now(timezone.utc).isoformat(),
        }

    def _advance_position(self, distance_km: float) -> None:
        remaining_distance = distance_km
        segment_count = len(self.route.waypoints)
        while remaining_distance > 0:
            start = self.route.waypoints[self.segment_index]
            end = self.route.waypoints[(self.segment_index + 1) % segment_count]
            segment_length = _distance_km(start, end)
            available_distance = segment_length - self.segment_progress_km
            if remaining_distance >= available_distance:
                remaining_distance -= available_distance
                self.segment_index = (self.segment_index + 1) % segment_count
                self.segment_progress_km = 0.0
            else:
                self.segment_progress_km += remaining_distance
                remaining_distance = 0.0

    def _position(self) -> Tuple[float, float, str]:
        start = self.route.waypoints[self.segment_index]
        end = self.route.waypoints[(self.segment_index + 1) % len(self.route.waypoints)]
        segment_length = _distance_km(start, end)
        fraction = self.segment_progress_km / segment_length
        latitude = start.latitude + (end.latitude - start.latitude) * fraction
        longitude = start.longitude + (end.longitude - start.longitude) * fraction
        return latitude, longitude, start.zone_id


class VehicleSimulator:
    """Owns a stable fleet and advances it one telemetry interval at a time."""

    def __init__(
        self,
        vehicle_count: int = 75,
        seed: int | None = None,
        movement_multiplier: float = DEFAULT_MOVEMENT_MULTIPLIER,
    ) -> None:
        if not 50 <= vehicle_count <= 100:
            raise ValueError("vehicle_count must be between 50 and 100")
        if not math.isfinite(movement_multiplier) or movement_multiplier <= 0:
            raise ValueError("movement_multiplier must be a finite positive number")
        self._rng = random.Random(seed)
        self.movement_multiplier = movement_multiplier
        zones = tuple(
            dict.fromkeys(
                waypoint.zone_id for route in ROUTES for waypoint in route.waypoints
            )
        )
        self.traffic = TrafficConditions(zones, self._rng)
        self.vehicles = self._create_fleet(vehicle_count)
        self._simulation_tick = 0

    def _create_fleet(self, vehicle_count: int) -> List[Vehicle]:
        vehicle_types = [
            VEHICLE_TYPES[index % len(VEHICLE_TYPES)]
            for index in range(vehicle_count)
        ]
        self._rng.shuffle(vehicle_types)
        vehicles = []
        for index, vehicle_type in enumerate(vehicle_types, start=1):
            route = self._rng.choice(ROUTES)
            segment_index = self._rng.randrange(len(route.waypoints))
            start = route.waypoints[segment_index]
            end = route.waypoints[(segment_index + 1) % len(route.waypoints)]
            segment_progress = self._rng.random() * _distance_km(start, end)
            minimum_speed, maximum_speed = VEHICLE_SPEED_RANGES[vehicle_type]
            cruise_speed = self._rng.uniform(minimum_speed, maximum_speed)
            speed_limit = min(maximum_speed, start.speed_limit_kmh)
            speed = self._rng.uniform(min(minimum_speed, speed_limit), speed_limit)
            vehicles.append(
                Vehicle(
                    vehicle_id=f"MH-SIM-{index:04d}",
                    vehicle_type=vehicle_type,
                    route=route,
                    segment_index=segment_index,
                    segment_progress_km=segment_progress,
                    speed_kmh=speed,
                    cruise_speed_kmh=cruise_speed,
                    movement_multiplier=self.movement_multiplier,
                    rng=self._rng,
                )
            )
        return vehicles

    def step(self, interval_seconds: float) -> List[dict]:
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("interval_seconds must be a finite positive number")
        self._simulation_tick += 1
        self.traffic.advance()
        return [
            vehicle.update(interval_seconds, self.traffic, self._simulation_tick)
            for vehicle in self.vehicles
        ]


def _distance_km(start: Waypoint, end: Waypoint) -> float:
    """Calculate great-circle distance for interpolating route position."""
    latitude_1 = math.radians(start.latitude)
    latitude_2 = math.radians(end.latitude)
    latitude_delta = latitude_2 - latitude_1
    longitude_delta = math.radians(end.longitude - start.longitude)
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(latitude_1)
        * math.cos(latitude_2)
        * math.sin(longitude_delta / 2) ** 2
    )
    return 6371.0 * 2 * math.atan2(math.sqrt(haversine), math.sqrt(1 - haversine))
