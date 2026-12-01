"""Tests for turning live snapshots into actual arrivals (fake snapshots, no database)."""
import pandas as pd

from analysis.live_delays import actual_arrivals, official_eta_error, prepare

START = pd.Timestamp("2026-11-30 22:00", tz="UTC")


def make_snapshots():
    """Two trains, three stops each, polled every 30s. The official ETA runs 10s late per minute out."""
    rows = []
    for trip in ["A", "B"]:
        for i, stop in enumerate(["s1", "s2", "s3"]):
            actual = START + pd.Timedelta(minutes=10 + 8 * i)
            t = START
            while t <= actual + pd.Timedelta(seconds=30):
                minutes_out = (actual - t).total_seconds() / 60
                rows.append({
                    "fetched_at": t, "trip_id": trip, "route_id": "1", "stop_id": stop,
                    "predicted_arrival": actual + pd.Timedelta(seconds=minutes_out * 10),
                    "delay_seconds": 60,
                })
                t += pd.Timedelta(seconds=30)
    # a trip that finished hours ago (stale) and a stop the poller never saw the train reach
    rows.append({"fetched_at": START, "trip_id": "Old", "route_id": "1", "stop_id": "x",
                 "predicted_arrival": START - pd.Timedelta(hours=11), "delay_seconds": 0})
    rows.append({"fetched_at": START, "trip_id": "C", "route_id": "1", "stop_id": "y",
                 "predicted_arrival": START + pd.Timedelta(minutes=40), "delay_seconds": 0})
    return pd.DataFrame(rows)


def test_finds_every_completed_arrival():
    arrived = actual_arrivals(prepare(make_snapshots()))
    assert len(arrived) == 6
    assert set(arrived["trip_id"]) == {"A", "B"}


def test_skips_stale_trips_and_unfinished_stops():
    arrived = actual_arrivals(prepare(make_snapshots()))
    assert "Old" not in set(arrived["trip_id"])
    assert "C" not in set(arrived["trip_id"])


def test_official_eta_error_grows_with_distance():
    df = prepare(make_snapshots())
    errors = official_eta_error(df, actual_arrivals(df))["official_eta_mae_minutes"].tolist()
    assert errors == sorted(errors)
    assert errors[0] < 1 < errors[-1]
