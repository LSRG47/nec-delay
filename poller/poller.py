"""Poll NJ Transit's GTFS-realtime rail feed every 30 seconds and store Northeast Corridor trains in TimescaleDB.

Each cycle: fetch the feed with an NJ Transit API token -> keep only NEC trains -> save the raw
bytes -> parse trip updates and vehicle positions -> insert rows.
Runs forever. Stop it with Ctrl + C.

Needs NJT_TOKEN (and NJT_USERNAME / NJT_PASSWORD so it can get a fresh token when the old one
expires) in the environment. Docker Compose reads them from the project's .env file.
"""
import logging
import os
import time
from datetime import datetime, timezone

import psycopg
import requests
from google.transit import gtfs_realtime_pb2

NJT_BASE = "https://raildata.njtransit.com/api/GTFSRT"
FEEDS = {
    "njt_rail": f"{NJT_BASE}/getTripUpdates",
}
KEEP_ROUTES = {"10"}   # NJ Transit routes.txt: route_id 10 = Northeast Corridor
INTERVAL_SECONDS = 30
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://nec:nec@localhost:5432/necdelay")

# NJ Transit limits how many tokens an account can request per day, so never ask for new tokens
# in a tight loop. Wait at least 10 minutes between requests; if tokens keep getting rejected
# quickly (bad password, account problem), double the wait each time, up to 6 hours.
MIN_TOKEN_WAIT = 10 * 60
MAX_TOKEN_WAIT = 6 * 3600
SHORT_LIVED_TOKEN = 2 * 3600

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("poller")

STATUS_NAMES = gtfs_realtime_pb2.VehiclePosition.VehicleStopStatus

# The feed often hasn't changed between 30-second polls. Remember each feed's last saved
# header timestamp and skip identical snapshots, so the tables don't fill with duplicates.
_last_saved: dict[str, int] = {}


class AuthError(Exception):
    """NJ Transit rejected the token, or we can't get a new one right now."""


def mint_token(username: str, password: str) -> str:
    """Ask NJ Transit for a new API token. Counts toward the daily token limit."""
    resp = requests.post(
        f"{NJT_BASE}/getToken",
        files={"username": (None, username), "password": (None, password)},   # multipart form
        headers={"accept": "text/plain"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    token = next((v for k, v in data.items() if "token" in k.lower() and isinstance(v, str) and v), None)
    if not token:
        # Only log field names: values could include the token.
        raise AuthError(f"getToken returned no token (fields: {sorted(data)})")
    return token


class NJTToken:
    """Holds the current API token and gets a new one only when NJ Transit rejects it."""

    def __init__(self, username=None, password=None, token=None, minter=mint_token, clock=time.monotonic):
        self.username, self.password = username, password
        self.value = token or None
        self._mint, self._clock = minter, clock
        self._last_mint = None
        self._wait = MIN_TOKEN_WAIT

    def get(self) -> str:
        if not self.value:
            self.refresh()
        return self.value

    def refresh(self) -> None:
        now = self._clock()
        if self._last_mint is not None:
            since = now - self._last_mint
            if since < self._wait:
                raise AuthError(f"token rejected; next new-token request allowed in {(self._wait - since) / 60:.0f} min")
            # A token that lasted under 2 hours suggests something is wrong: back off harder.
            self._wait = min(self._wait * 2, MAX_TOKEN_WAIT) if since < SHORT_LIVED_TOKEN else MIN_TOKEN_WAIT
        if not (self.username and self.password):
            raise AuthError("token rejected and NJT_USERNAME / NJT_PASSWORD aren't set, so I can't get a new one")
        self._last_mint = now
        self.value = None
        self.value = self._mint(self.username, self.password)
        log.info("Got a new NJ Transit token")


def check_feed_response(status: int, body: bytes) -> None:
    """Raise if the response isn't a GTFS-RT feed. A real feed starts with its header (protobuf byte 0x0A)."""
    is_feed = body.startswith(b"\n")
    snippet = body[:200].decode("utf-8", "replace")
    if status in (401, 403) or (not is_feed and "token" in snippet.lower()):
        raise AuthError(f"HTTP {status}")
    if status != 200 or not is_feed:
        raise RuntimeError(f"HTTP {status}, not a GTFS-RT feed: {snippet!r}")


def fetch(url: str, token: NJTToken, attempts: int = 3) -> bytes:
    """Download the feed. On a rejected token, get a new one and retry; on network errors, wait 1s, 2s."""
    for attempt in range(attempts):
        try:
            resp = requests.post(url, files={"token": (None, token.get())}, timeout=15)
            check_feed_response(resp.status_code, resp.content)
            return resp.content
        except AuthError:
            if attempt == attempts - 1:
                raise
            log.warning("NJ Transit rejected the token, getting a new one")
            token.refresh()   # raises AuthError if we asked for one too recently
        except requests.RequestException:
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** attempt)


def keep_routes(feed, routes):
    """Return a copy of the feed with only trains on the given routes (vehicles matched by trip_id if needed)."""
    out = gtfs_realtime_pb2.FeedMessage()
    out.header.CopyFrom(feed.header)
    trips = {e.trip_update.trip.trip_id for e in feed.entity
             if e.HasField("trip_update") and e.trip_update.trip.route_id in routes}
    for e in feed.entity:
        if e.HasField("trip_update"):
            keep = e.trip_update.trip.route_id in routes
        elif e.HasField("vehicle"):
            t = e.vehicle.trip
            keep = t.route_id in routes or (not t.route_id and t.trip_id in trips)
        else:
            keep = False
        if keep:
            out.entity.add().CopyFrom(e)
    return out


def is_new_snapshot(name: str, feed) -> bool:
    ts = feed.header.timestamp
    return not (ts and _last_saved.get(name) == ts)


def remember_snapshot(name: str, feed) -> None:
    _last_saved[name] = feed.header.timestamp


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


def poll_once(conn, token: NJTToken):
    for name, url in FEEDS.items():
        started = time.monotonic()
        try:
            full_raw = fetch(url, token)
            fetched_at = datetime.now(timezone.utc)
            full = gtfs_realtime_pb2.FeedMessage()
            full.ParseFromString(full_raw)
            if not is_new_snapshot(name, full):
                log.info("%s: unchanged since last poll, skipped", name)
                continue
            # Store only NEC trains (about a fifth of the feed) to keep the database small.
            feed = keep_routes(full, KEEP_ROUTES)
            raw = feed.SerializeToString()
            trip_rows, vehicle_rows = parse(feed, fetched_at)
            save(conn, name, fetched_at, raw, trip_rows, vehicle_rows)
            remember_snapshot(name, full)   # only after a successful save
            ms = (time.monotonic() - started) * 1000
            log.info("%s: %d NEC trains (of %d), %d stop updates, %d vehicles in %.0f ms",
                     name, len(feed.entity), len(full.entity), len(trip_rows), len(vehicle_rows), ms)
        except Exception:
            # One bad response must not kill the poller: log it, undo the partial insert, keep going.
            log.exception("%s: cycle failed", name)
            if not conn.closed:
                conn.rollback()


def token_from_env() -> NJTToken:
    token = NJTToken(
        username=os.environ.get("NJT_USERNAME"),
        password=os.environ.get("NJT_PASSWORD"),
        token=os.environ.get("NJT_TOKEN"),
    )
    if not token.value and not (token.username and token.password):
        raise SystemExit("Set NJT_TOKEN, or NJT_USERNAME and NJT_PASSWORD, in .env")
    if not (token.username and token.password):
        log.warning("NJT_USERNAME / NJT_PASSWORD not set: polling stops working when NJT_TOKEN expires")
    return token


def main():
    token = token_from_env()
    conn = psycopg.connect(DATABASE_URL)
    log.info("Polling %d feed(s) every %ds. Ctrl + C to stop.", len(FEEDS), INTERVAL_SECONDS)
    while True:
        cycle_start = time.monotonic()
        if conn.closed:
            log.warning("Database connection lost, reconnecting")
            conn = psycopg.connect(DATABASE_URL)
        poll_once(conn, token)
        time.sleep(max(0, INTERVAL_SECONDS - (time.monotonic() - cycle_start)))


if __name__ == "__main__":
    main()
