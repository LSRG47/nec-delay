"""Live board tests with hand-made trips and a fake model (no database, no real model)."""
from datetime import datetime, timedelta, timezone

from api.live_board import build_board

NOW = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
STATIONS = {84: "Metuchen", 38: "Edison", 103: "New Brunswick", 32905: "Hamilton", 148: "Trenton"}
TERMINAL_VIA = {148: 32905}


def at(minutes):
    return NOW + timedelta(minutes=minutes)


def stop(stop_id, seq, minutes, delay_min):
    """A stop NJ Transit predicts `minutes` from NOW, running `delay_min` late."""
    t = at(minutes)
    return (str(stop_id), seq, t, t, int(delay_min * 60))


def fake_model(calls):
    def predict(requests):
        calls.extend(requests)
        return [now_delay + 1 for _, _, now_delay, _, _ in requests]   # "one more minute late"
    return predict


def test_running_train_gets_predictions_for_stops_ahead():
    trips = {"T1": [stop(84, 1, -2, 4), stop(38, 2, 3, 4), stop(103, 3, 9, 5)]}
    calls = []
    board = build_board(trips, NOW, STATIONS, TERMINAL_VIA, fake_model(calls))
    assert len(board) == 1
    train = board[0]
    assert train["last_stop"] == "Metuchen" and train["status"] == "running"
    assert train["destination"] == "New Brunswick"
    assert [s["stop"] for s in train["stops"]] == ["Edison", "New Brunswick"]
    assert train["stops"][0]["official_delay_minutes"] == 4
    assert train["stops"][0]["model_delay_minutes"] == 5          # 4 now + 1 from the fake model
    # Model inputs: from Metuchen, stops ahead by sequence, scheduled minutes between the stops
    assert calls[0][:4] == (84, 38, 4, 1)
    assert round(calls[0][4]) == 5                                 # scheduled 6 min ago -> 1 min ahead


def test_finished_trips_are_dropped():
    trips = {"old": [stop(84, 1, -60, 2), stop(38, 2, -50, 2)]}
    assert build_board(trips, NOW, STATIONS, TERMINAL_VIA, fake_model([])) == []


def test_early_trains_are_clipped_to_zero_for_the_model():
    trips = {"T1": [stop(84, 1, -1, -2), stop(38, 2, 4, -1)]}
    calls = []
    board = build_board(trips, NOW, STATIONS, TERMINAL_VIA, fake_model(calls))
    assert calls[0][2] == 0
    assert board[0]["delay_now_minutes"] == -2                     # the board still shows the real value


def test_terminal_uses_the_stop_before_and_is_marked_approximate():
    trips = {"T1": [stop(103, 1, -1, 3), stop(32905, 2, 20, 3), stop(148, 3, 26, 3)]}
    calls = []
    board = build_board(trips, NOW, STATIONS, TERMINAL_VIA, fake_model(calls))
    trenton = board[0]["stops"][-1]
    assert trenton["stop"] == "Trenton" and trenton["approximate"] is True
    assert trenton["model_delay_minutes"] == 4                     # Hamilton's prediction
    assert all(c[1] != 148 for c in calls)                         # never asks the model about Trenton


def test_trains_sorted_by_next_arrival():
    trips = {
        "later": [stop(84, 1, -1, 0), stop(38, 2, 10, 0)],
        "sooner": [stop(84, 1, -1, 0), stop(38, 2, 2, 0)],
    }
    board = build_board(trips, NOW, STATIONS, TERMINAL_VIA, fake_model([]))
    assert [t["trip_id"] for t in board] == ["sooner", "later"]
