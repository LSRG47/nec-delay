"""Poller parsing tests using a hand-built feed (no network, no database)."""
from datetime import datetime, timezone

from google.transit import gtfs_realtime_pb2

from poller.poller import parse

NOW = datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc)


def make_feed():
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    e = feed.entity.add()
    e.id = "1"
    tu = e.trip_update
    tu.trip.trip_id = "T1"
    tu.trip.route_id = "6"
    origin = tu.stop_time_update.add()       # origin stop: departure only, no arrival
    origin.stop_id = "113"
    origin.departure.time = 1796033000
    origin.departure.delay = 60
    nxt = tu.stop_time_update.add()
    nxt.stop_id = "99"
    nxt.arrival.time = 1796033908
    nxt.arrival.delay = -32
    v = feed.entity.add()
    v.id = "2"
    v.vehicle.trip.trip_id = "T1"
    v.vehicle.vehicle.id = "V1"
    v.vehicle.position.latitude = 40.7
    v.vehicle.position.longitude = -73.9
    v.vehicle.current_status = gtfs_realtime_pb2.VehiclePosition.STOPPED_AT
    return feed


def test_parse_counts():
    trips, vehicles = parse(make_feed(), NOW)
    assert len(trips) == 2
    assert len(vehicles) == 1


def test_origin_stop_has_no_arrival_but_keeps_departure_delay():
    trips, _ = parse(make_feed(), NOW)
    origin = trips[0]
    assert origin[3] == "113"
    assert origin[5] is None              # predicted_arrival
    assert origin[6] is not None          # predicted_departure
    assert origin[7] == 60                # delay taken from departure


def test_early_train_has_negative_delay():
    trips, _ = parse(make_feed(), NOW)
    assert trips[1][7] == -32


def test_vehicle_status_is_readable():
    _, vehicles = parse(make_feed(), NOW)
    assert vehicles[0][6] == "STOPPED_AT"


def test_unchanged_feed_is_skipped_until_it_changes():
    from poller.poller import is_new_snapshot, remember_snapshot
    feed = make_feed()
    feed.header.timestamp = 1796033000
    assert is_new_snapshot("test-feed", feed)
    remember_snapshot("test-feed", feed)
    assert not is_new_snapshot("test-feed", feed)
    feed.header.timestamp += 30
    assert is_new_snapshot("test-feed", feed)
