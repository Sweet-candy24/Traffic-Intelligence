from datetime import datetime, timezone
import json
import logging
import math
import threading

from kafka.errors import KafkaError

from src.config import Settings
from src.models import TelemetryEvent
from src.simulator import cli as simulator_cli
from src.simulator.publisher import KafkaTelemetryPublisher
from src.simulator.simulation import (
    DEFAULT_MOVEMENT_MULTIPLIER,
    VEHICLE_SPEED_RANGES,
    VehicleSimulator,
)
from src.state_store import StateStore


def _settings(monkeypatch) -> Settings:
    monkeypatch.setenv("KAFKA_SASL_USERNAME", "sim-test-user")
    monkeypatch.setenv("KAFKA_SASL_PASSWORD", "sim-test-password")
    monkeypatch.setenv("KAFKA_TELEMETRY_TOPIC", "frost-byte_vehicle-telemetry")
    monkeypatch.setenv("KAFKA_RESULTS_TOPIC", "frost-byte_traffic-results")
    monkeypatch.setenv("KAFKA_CONSUMER_GROUP_ID", "sim-test-group")
    return Settings.from_env()


def test_simulator_generates_stable_mumbai_telemetry(caplog):
    caplog.set_level(logging.DEBUG, logger="src.simulator.simulation")
    simulator = VehicleSimulator(vehicle_count=50, seed=7)
    first_batch = simulator.step(1.0)
    second_batch = simulator.step(1.0)

    assert len(first_batch) == 50
    assert {event["vehicle_id"] for event in first_batch} == {
        event["vehicle_id"] for event in second_batch
    }
    assert {event["vehicle_type"] for event in first_batch} == {
        "car",
        "motorcycle",
        "bus",
        "truck",
    }
    vehicles_by_id = {vehicle.vehicle_id: vehicle for vehicle in simulator.vehicles}
    for event in first_batch + second_batch:
        TelemetryEvent.model_validate(event)
        assert set(event) == {
            "vehicle_id",
            "vehicle_type",
            "latitude",
            "longitude",
            "speed_kmh",
            "zone_id",
            "event_time",
        }
        assert 18.9 <= event["latitude"] <= 19.2
        assert 72.7 <= event["longitude"] <= 73.0
        assert event["speed_kmh"] >= 0
        assert (
            event["speed_kmh"]
            <= VEHICLE_SPEED_RANGES[vehicles_by_id[event["vehicle_id"]].vehicle_type][1]
        )
        assert datetime.fromisoformat(event["event_time"]).utcoffset().total_seconds() == 0
    assert all(
        datetime.fromisoformat(event["event_time"]).tzinfo == timezone.utc
        for event in first_batch
    )
    first_by_id = {event["vehicle_id"]: event for event in first_batch}
    second_by_id = {event["vehicle_id"]: event for event in second_batch}
    assert any(
        (first_by_id[vehicle_id]["latitude"], first_by_id[vehicle_id]["longitude"])
        != (second_by_id[vehicle_id]["latitude"], second_by_id[vehicle_id]["longitude"])
        for vehicle_id in first_by_id
    )
    movement_log = next(
        record
        for record in caplog.records
        if record.name == "src.simulator.simulation"
        and record.getMessage() == "vehicle position advanced"
    )
    assert movement_log.extra_fields["vehicle_id"]
    assert movement_log.extra_fields["previous_coordinates"]
    assert movement_log.extra_fields["new_coordinates"]
    assert movement_log.extra_fields["distance_moved_m"] >= 0
    assert movement_log.extra_fields["simulation_tick"] == 1

    for vehicle in simulator.vehicles:
        latitude, longitude, zone_id = vehicle._position()
        start = vehicle.route.waypoints[vehicle.segment_index]
        end = vehicle.route.waypoints[
            (vehicle.segment_index + 1) % len(vehicle.route.waypoints)
        ]
        assert zone_id == start.zone_id
        assert min(start.latitude, end.latitude) - 0.00001 <= latitude
        assert latitude <= max(start.latitude, end.latitude) + 0.00001
        assert min(start.longitude, end.longitude) - 0.00001 <= longitude
        assert longitude <= max(start.longitude, end.longitude) + 0.00001


def test_publisher_reuses_kafka_settings_and_reconnects_without_logging_secrets(
    monkeypatch, caplog
):
    settings = _settings(monkeypatch)
    captured_configs = []

    class SuccessfulSend:
        def get(self, timeout):
            assert timeout == 30

    class FakeProducer:
        def __init__(self, **config):
            captured_configs.append(config)
            self.attempt = len(captured_configs)

        def send(self, topic, key, value):
            assert topic == "frost-byte_vehicle-telemetry"
            assert key == value["vehicle_id"]
            if self.attempt == 1:
                raise KafkaError("sasl_plain_password=sim-test-password")
            return SuccessfulSend()

        def close(self, timeout):
            assert timeout == 10

        def flush(self, timeout):
            assert timeout == 10

    class ImmediateWaitEvent:
        def is_set(self):
            return False

        def wait(self, timeout):
            assert timeout > 0
            return False

    publisher = KafkaTelemetryPublisher(
        settings,
        producer_factory=FakeProducer,
        initial_backoff_seconds=0.01,
        maximum_backoff_seconds=0.02,
    )
    caplog.set_level(logging.WARNING)

    assert publisher.publish({"vehicle_id": "MH-SIM-0001"}, ImmediateWaitEvent())
    publisher.close()

    assert len(captured_configs) == 2
    assert captured_configs[0]["bootstrap_servers"] == settings.kafka_bootstrap_servers
    assert captured_configs[0]["sasl_plain_username"] == "sim-test-user"
    assert captured_configs[0]["sasl_plain_password"] == "sim-test-password"
    assert "sim-test-password" not in caplog.text
    assert "sasl_plain_password=" not in caplog.text


def test_publisher_sends_updated_coordinates_for_stable_vehicle(monkeypatch):
    settings = _settings(monkeypatch)
    sent_messages = []

    class SuccessfulSend:
        def get(self, timeout):
            assert timeout == 30

    class CapturingProducer:
        def __init__(self, **config):
            self._value_serializer = config["value_serializer"]

        def send(self, topic, key, value):
            sent_messages.append(
                (topic, key, json.loads(self._value_serializer(value)))
            )
            return SuccessfulSend()

        def close(self, timeout):
            assert timeout == 10

        def flush(self, timeout):
            assert timeout == 10

    simulator = VehicleSimulator(vehicle_count=50, seed=7)
    vehicle_id = simulator.vehicles[0].vehicle_id
    publisher = KafkaTelemetryPublisher(settings, producer_factory=CapturingProducer)
    stop_event = threading.Event()
    published_events = []

    for _ in range(2):
        event = next(
            event
            for event in simulator.step(1.0)
            if event["vehicle_id"] == vehicle_id
        )
        assert publisher.publish(event, stop_event)
        published_events.append(event)

    publisher.close()

    assert len(sent_messages) == 2
    assert all(topic == settings.kafka_telemetry_topic for topic, _, _ in sent_messages)
    assert all(key == vehicle_id for _, key, _ in sent_messages)
    assert sent_messages[0][2]["latitude"] != sent_messages[1][2]["latitude"] or (
        sent_messages[0][2]["longitude"] != sent_messages[1][2]["longitude"]
    )
    assert published_events[1]["event_time"] > published_events[0]["event_time"]


def test_state_store_keeps_newest_simulated_vehicle_position():
    simulator = VehicleSimulator(vehicle_count=50, seed=7)
    vehicle_id = simulator.vehicles[0].vehicle_id
    store = StateStore()
    events = []

    for _ in range(60):
        event = next(
            event
            for event in simulator.step(1.0)
            if event["vehicle_id"] == vehicle_id
        )
        assert store.update(TelemetryEvent.model_validate(event))
        events.append(event)

    initial = events[0]
    latest = events[-1]
    snapshot = store.get(vehicle_id)
    assert snapshot is not None
    assert snapshot.latitude == latest["latitude"]
    assert snapshot.longitude == latest["longitude"]
    assert snapshot.event_time == datetime.fromisoformat(latest["event_time"])
    assert (
        (snapshot.latitude, snapshot.longitude)
        != (initial["latitude"], initial["longitude"])
    )
    assert store.update(TelemetryEvent.model_validate(initial)) is False
    assert store.get(vehicle_id) == snapshot


def test_simulation_uses_elapsed_wall_time_when_kafka_publish_is_slow(monkeypatch):
    class FakeClock:
        current = 100.0

        def monotonic(self):
            return self.current

        def advance(self, seconds):
            self.current += seconds

    class RecordingSimulator:
        def __init__(self):
            self.intervals = []

        def step(self, interval_seconds):
            self.intervals.append(interval_seconds)
            return [{"vehicle_id": "MH-SIM-0001"}]

    class SlowPublisher:
        calls = 0

        def __init__(self, clock):
            self.clock = clock

        def publish(self, event, stop_event):
            assert event["vehicle_id"] == "MH-SIM-0001"
            self.calls += 1
            self.clock.advance(2.5)
            if self.calls == 2:
                stop_event.set()
            return True

    clock = FakeClock()
    monkeypatch.setattr(simulator_cli.time, "monotonic", clock.monotonic)
    simulator = RecordingSimulator()
    publisher = SlowPublisher(clock)
    stop_event = threading.Event()

    simulator_cli._publish_loop(simulator, publisher, 1.0, stop_event)

    assert simulator.intervals == [1.0, 2.5]


def test_simulator_rejects_vehicle_counts_outside_requested_range():
    for vehicle_count in (49, 101):
        try:
            VehicleSimulator(vehicle_count=vehicle_count)
        except ValueError as exc:
            assert "between 50 and 100" in str(exc)
        else:
            raise AssertionError("invalid vehicle count should be rejected")


def test_vehicle_speed_ranges_and_movement_multiplier():
    assert VehicleSimulator(seed=19).movement_multiplier == DEFAULT_MOVEMENT_MULTIPLIER
    baseline = VehicleSimulator(vehicle_count=50, seed=19, movement_multiplier=1.0)
    accelerated = VehicleSimulator(vehicle_count=50, seed=19, movement_multiplier=3.0)
    baseline_speeds = {}
    accelerated_speeds = {}

    for baseline_vehicle, accelerated_vehicle in zip(
        baseline.vehicles, accelerated.vehicles
    ):
        assert baseline_vehicle.vehicle_id == accelerated_vehicle.vehicle_id
        assert baseline_vehicle.vehicle_type == accelerated_vehicle.vehicle_type
        assert baseline_vehicle.cruise_speed_kmh == accelerated_vehicle.cruise_speed_kmh
        minimum, maximum = VEHICLE_SPEED_RANGES[baseline_vehicle.vehicle_type]
        assert minimum <= baseline_vehicle.cruise_speed_kmh <= maximum
        baseline_speeds[baseline_vehicle.vehicle_id] = 0.0
        accelerated_speeds[baseline_vehicle.vehicle_id] = 0.0

    for _ in range(20):
        baseline_events = baseline.step(1.0)
        accelerated_events = accelerated.step(1.0)
        for event in baseline_events:
            baseline_speeds[event["vehicle_id"]] += event["speed_kmh"]
        for event in accelerated_events:
            accelerated_speeds[event["vehicle_id"]] += event["speed_kmh"]

    assert sum(accelerated_speeds.values()) > sum(baseline_speeds.values())


def test_reported_speed_matches_gps_displacement():
    simulator = VehicleSimulator(vehicle_count=50, seed=23, movement_multiplier=3.0)
    vehicle = simulator.vehicles[0]
    vehicle.segment_progress_km = 0.1
    previous_latitude, previous_longitude, _ = vehicle._position()
    previous_speed = vehicle.speed_kmh
    interval_seconds = 0.5

    event = next(
        event
        for event in simulator.step(interval_seconds)
        if event["vehicle_id"] == vehicle.vehicle_id
    )
    actual_distance_m = _haversine_m(
        previous_latitude,
        previous_longitude,
        event["latitude"],
        event["longitude"],
    )
    expected_distance_m = (
        (previous_speed + event["speed_kmh"]) * 0.5 * interval_seconds / 3.6
    )

    assert actual_distance_m > 0
    assert abs(actual_distance_m - expected_distance_m) < 0.5


def test_stopped_vehicle_position_does_not_change():
    simulator = VehicleSimulator(vehicle_count=50, seed=29)
    vehicle = simulator.vehicles[0]
    vehicle.stopped = True
    vehicle.stop_duration_seconds = 30.0
    vehicle.speed_kmh = 0.0
    previous_position = vehicle._position()
    previous_progress = vehicle.segment_progress_km

    event = next(
        event
        for event in simulator.step(1.0)
        if event["vehicle_id"] == vehicle.vehicle_id
    )

    assert (event["latitude"], event["longitude"]) == (
        round(previous_position[0], 6),
        round(previous_position[1], 6),
    )
    assert vehicle.segment_progress_km == previous_progress
    assert event["speed_kmh"] == 0.0


def _haversine_m(latitude_1, longitude_1, latitude_2, longitude_2):
    latitude_1, longitude_1, latitude_2, longitude_2 = map(
        math.radians, (latitude_1, longitude_1, latitude_2, longitude_2)
    )
    latitude_delta = latitude_2 - latitude_1
    longitude_delta = longitude_2 - longitude_1
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(latitude_1)
        * math.cos(latitude_2)
        * math.sin(longitude_delta / 2) ** 2
    )
    return 6_371_000 * 2 * math.atan2(
        math.sqrt(haversine), math.sqrt(1 - haversine)
    )
