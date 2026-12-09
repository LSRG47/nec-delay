"""NJ Transit feed handling tests: route filtering, response checks, token refresh limits (no network)."""
import pytest
from google.transit import gtfs_realtime_pb2

from poller.poller import AuthError, NJTToken, check_feed_response, keep_routes


def make_feed():
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = 1796854431
    for i, route in enumerate(["10", "6", "10"]):
        e = feed.entity.add()
        e.id = f"tu{i}"
        e.trip_update.trip.trip_id = f"T{i}"
        e.trip_update.trip.route_id = route
        e.trip_update.stop_time_update.add().stop_id = "63"
    v = feed.entity.add()                  # vehicle with no route_id: matched through its trip
    v.id = "v0"
    v.vehicle.trip.trip_id = "T0"
    other = feed.entity.add()              # vehicle on another line
    other.id = "v1"
    other.vehicle.trip.trip_id = "T1"
    return feed


def test_keep_routes_keeps_only_nec_trains_and_their_vehicles():
    out = keep_routes(make_feed(), {"10"})
    assert [e.id for e in out.entity] == ["tu0", "tu2", "v0"]
    assert out.header.timestamp == 1796854431


def test_filtered_feed_round_trips_as_a_valid_feed():
    raw = keep_routes(make_feed(), {"10"}).SerializeToString()
    check_feed_response(200, raw)          # starts with the header byte, so it's accepted
    again = gtfs_realtime_pb2.FeedMessage()
    again.ParseFromString(raw)
    assert len(again.entity) == 3


def test_rejected_token_raises_auth_error():
    with pytest.raises(AuthError):
        check_feed_response(401, b"")
    with pytest.raises(AuthError):
        check_feed_response(200, b'{"errorMessage": "Invalid token."}')


def test_other_bad_responses_are_not_auth_errors():
    with pytest.raises(RuntimeError):
        check_feed_response(500, b"<html>Server Error</html>")
    with pytest.raises(RuntimeError):
        check_feed_response(200, b"")


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_token_refresh_is_rate_limited_and_backs_off():
    clock, minted = FakeClock(), []
    tok = NJTToken("user", "pw", token="old", clock=clock,
                   minter=lambda u, p: minted.append(1) or f"new{len(minted)}")
    assert tok.get() == "old"              # reuse the saved token, no request
    tok.refresh()
    assert tok.value == "new1"
    clock.now += 5 * 60                    # rejected again 5 minutes later: too soon to ask
    with pytest.raises(AuthError):
        tok.refresh()
    clock.now += 6 * 60                    # 11 minutes after the last request: allowed, wait doubles
    tok.refresh()
    clock.now += 15 * 60                   # 15 < 20 minutes: still blocked
    with pytest.raises(AuthError):
        tok.refresh()
    assert len(minted) == 2


def test_long_lived_token_resets_the_wait():
    clock = FakeClock()
    tok = NJTToken("user", "pw", clock=clock, minter=lambda u, p: "t")
    tok.get()
    clock.now += 11 * 60
    tok.refresh()                          # wait is now 20 minutes
    clock.now += 3 * 3600                  # this token lasted 3 hours: normal expiry
    tok.refresh()
    clock.now += 11 * 60                   # back to the 10-minute minimum
    tok.refresh()


def test_no_password_means_no_refresh():
    tok = NJTToken(token="old")
    with pytest.raises(AuthError):
        tok.refresh()


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self.content = status, body


def test_fetch_gets_a_new_token_after_a_rejection(monkeypatch):
    from poller import poller
    good = make_feed().SerializeToString()
    sent = []

    def fake_post(url, files, timeout):
        sent.append(files["token"][1])
        return FakeResponse(401, b"") if files["token"][1] == "expired" else FakeResponse(200, good)

    monkeypatch.setattr(poller.requests, "post", fake_post)
    tok = NJTToken("user", "pw", token="expired", clock=FakeClock(), minter=lambda u, p: "fresh")
    assert poller.fetch("https://example/feed", tok) == good
    assert sent == ["expired", "fresh"]
