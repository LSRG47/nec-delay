"""Poll GTFS-realtime train feeds every 30 seconds and store them in TimescaleDB.

Each cycle: fetch the feed -> save the raw bytes -> parse trip updates and vehicle positions -> insert rows.
Runs forever. Stop it with Ctrl + C.
"""
import logging
import os
import time
from datetime import datetime, timezone

import psycopg
import requests
from google.transit import gtfs_realtime_pb2

FEEDS = {
    "lirr": "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/lirr%2Fgtfs-lirr",
}
INTERVAL_SECONDS = 30
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://nec:nec@localhost:5432/necdelay")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("poller")

STATUS_NAMES = gtfs_realtime_pb2.VehiclePosition.VehicleStopStatus

# The feed often hasn't changed between 30-second polls. Remember each feed's last saved
# header timestamp and skip identical snapshots, so the tables don't fill with duplicates.
_last_saved: dict[str, int] = {}


def is_new_snapshot(name: str, feed) -> bool:
    ts = feed.header.timestamp
    return not (ts and _last_saved.get(name) == ts)


def remember_snapshot(name: str, feed) -> None:
    _last_saved[name] = feed.header.timestamp


def fetch(url: str, attempts: int = 3) -> bytes:
    """Download the feed, retrying with a growing wait (1s, 2s) if a request fails."""
    for attempt in range(attempts):
        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            return resp.content
        except requests.RequestException:
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** attempt)


def to_time(seconds: int):
    """GTFS-RT uses Unix seconds; 0 means 'not provided'."""
    return datetime.fromtimestamp(seconds, tz=timezone.utc) if seconds else None


def parse(feed, fetched_at):
    """Turn one feed message into rows for trip_updates and vehicle_positions."""
    trip_rows, vehicle_rows = [], []
    for entity in feed.entity:
        if entity.HasField("trip_update"):
            tu = entity.trip_update
            for stu in tu.stop_time_update:
                arr = stu.arrival if stu.HasField("arrival") else None
                dep = stu.departure if stu.HasField("departure") else None
                delay = None
                if arr is not None and arr.HasField("delay"):
                    delay = arr.delay
                elif dep is not None and dep.HasField("delay"):
                    delay = dep.delay
                trip_rows.append((
                    fetched_at,
                    tu.trip.trip_id,
                    tu.trip.route_id or None,
                    stu.stop_id or None,
                    stu.stop_sequence if stu.HasField("stop_sequence") else None,
                    to_time(arr.time) if arr is not None else None,
                    to_time(dep.time) if dep is not None else None,
                    delay,
                ))
        if entity.HasField("vehicle"):
            v = entity.vehicle
            has_pos = v.HasField("position")
            vehicle_rows.append((
                fetched_at,
                v.trip.trip_id or None,
                v.vehicle.id or None,
                v.position.latitude if has_pos else None,
                v.position.longitude if has_pos else None,
                v.stop_id or None,
                STATUS_NAMES.Name(v.current_status) if v.HasField("current_status") else None,
            ))
    return trip_rows, vehicle_rows


def save(conn, name, fetched_at, raw, trip_rows, vehicle_rows):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO raw_snapshots (fetched_at, feed, payload) VALUES (%s, %s, %s)",
            (fetched_at, name, raw),
        )
        cur.executemany(
            """INSERT INTO trip_updates (fetched_at, trip_id, route_id, stop_id, stop_sequence,
                   predicted_arrival, predicted_departure, delay_seconds)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            trip_rows,
        )
        if vehicle_rows:
            cur.executemany(
                """INSERT INTO vehicle_positions (fetched_at, trip_id, vehicle_id, lat, lon,
                       current_stop_id, current_status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                vehicle_rows,
            )
    conn.commit()


def poll_once(conn):
    for name, url in FEEDS.items():
        started = time.monotonic()
        try:
            raw = fetch(url)
            fetched_at = datetime.now(timezone.utc)
            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(raw)
            if not is_new_snapshot(name, feed):
                log.info("%s: unchanged since last poll, skipped", name)
                continue
            trip_rows, vehicle_rows = parse(feed, fetched_at)
            save(conn, name, fetched_at, raw, trip_rows, vehicle_rows)
            remember_snapshot(name, feed)   # only after a successful save
            ms = (time.monotonic() - started) * 1000
            log.info("%s: %d stop updates, %d vehicles, %d bytes in %.0f ms",
                     name, len(trip_rows), len(vehicle_rows), len(raw), ms)
        except Exception:
            # One bad response must not kill the poller: log it, undo the partial insert, keep going.
            log.exception("%s: cycle failed", name)
            if not conn.closed:
                conn.rollback()


def main():
    conn = psycopg.connect(DATABASE_URL)
    log.info("Polling %d feed(s) every %ds. Ctrl + C to stop.", len(FEEDS), INTERVAL_SECONDS)
    while True:
        cycle_start = time.monotonic()
        if conn.closed:
            log.warning("Database connection lost, reconnecting")
            conn = psycopg.connect(DATABASE_URL)
        poll_once(conn)
        time.sleep(max(0, INTERVAL_SECONDS - (time.monotonic() - cycle_start)))


if __name__ == "__main__":
    main()
