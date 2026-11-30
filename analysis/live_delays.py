"""Turn live feed snapshots into actual arrival times, then measure how accurate the official ETAs were.

How "actual arrival" is found: the feed keeps predicting a stop until the train passes it, then drops it.
So the last prediction we saw for a (trip, stop) is the arrival time, as long as we saw it within
2 minutes of that time. If the last sighting was earlier (for example, the poller was off), we skip it.
"""
import os

import pandas as pd
import psycopg

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://nec:nec@localhost:5432/necdelay")
NY = "America/New_York"
HORIZONS = [2, 5, 10, 15, 20]       # minutes before arrival
MAX_FINAL_GAP_SECONDS = 120
KEYS = ["trip_id", "service_date", "stop_id"]


def load() -> pd.DataFrame:
    with psycopg.connect(DATABASE_URL) as conn:
        cur = conn.execute(
            """SELECT fetched_at, trip_id, route_id, stop_id, predicted_arrival, delay_seconds
               FROM trip_updates
               WHERE predicted_arrival IS NOT NULL"""
        )
        cols = [d.name for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Drop stale rows (trips already long finished) and label each row with its service date."""
    df = df.copy()
    df["fetched_at"] = pd.to_datetime(df["fetched_at"], utc=True)
    df["predicted_arrival"] = pd.to_datetime(df["predicted_arrival"], utc=True)
    df = df[df["predicted_arrival"] >= df["fetched_at"] - pd.Timedelta(minutes=30)]
    df["service_date"] = df["predicted_arrival"].dt.tz_convert(NY).dt.date
    return df


def actual_arrivals(df: pd.DataFrame) -> pd.DataFrame:
    """One row per (trip, date, stop) the train actually reached while we were watching."""
    last = df.sort_values("fetched_at").groupby(KEYS).tail(1)
    gap = (last["predicted_arrival"] - last["fetched_at"]).dt.total_seconds().abs()
    arrived = last[gap <= MAX_FINAL_GAP_SECONDS]
    return arrived.rename(columns={
        "predicted_arrival": "actual_arrival",
        "delay_seconds": "final_delay_seconds",
    })[KEYS + ["route_id", "actual_arrival", "final_delay_seconds"]]


def official_eta_error(df: pd.DataFrame, arrived: pd.DataFrame) -> pd.DataFrame:
    """How far off the official prediction was, N minutes before the train arrived."""
    m = df.merge(arrived[KEYS + ["actual_arrival"]], on=KEYS)
    m["minutes_before"] = (m["actual_arrival"] - m["fetched_at"]).dt.total_seconds() / 60
    m["error_minutes"] = (m["predicted_arrival"] - m["actual_arrival"]).dt.total_seconds().abs() / 60
    rows = []
    for h in HORIZONS:
        window = m[(m["minutes_before"] >= h - 1) & (m["minutes_before"] < h + 1)]
        # keep one prediction per trip-stop: the one closest to exactly h minutes out
        window = window.assign(off=(window["minutes_before"] - h).abs())
        window = window.sort_values("off").groupby(KEYS).head(1)
        rows.append({
            "minutes_before_arrival": h,
            "predictions": len(window),
            "official_eta_mae_minutes": round(window["error_minutes"].mean(), 2) if len(window) else None,
        })
    return pd.DataFrame(rows)


def main():
    raw = load()
    df = prepare(raw)
    arrived = actual_arrivals(df)
    print(f"Snapshot rows: {len(raw):,}   usable: {len(df):,}")
    print(f"Observed {arrived['trip_id'].nunique():,} trips arriving at {len(arrived):,} stops")
    if arrived.empty:
        print("No completed arrivals yet. Let the poller run longer.")
        return
    delay_min = arrived["final_delay_seconds"].dropna() / 60
    print(f"Average delay at arrival: {delay_min.mean():.1f} min   "
          f"on time (< 5 min late): {100 * (delay_min < 5).mean():.0f}%")
    print("\nHow accurate were the official ETAs?")
    print(official_eta_error(df, arrived).to_string(index=False))


if __name__ == "__main__":
    main()
