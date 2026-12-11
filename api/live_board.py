"""Live board: every NEC train in the latest snapshot, with NJ Transit's delay and the model's for each stop ahead.

Kept free of the database and the model so it can be tested with plain Python values.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

FINISHED_GRACE = timedelta(minutes=5)   # trips whose last stop passed longer ago than this are done
MAX_STOPS_AHEAD = 16                    # the model was trained on 1 to 16 stops ahead


@dataclass
class Stop:
    stop_id: int
    seq: int | None
    arrival: datetime            # predicted arrival (departure if there's no arrival)
    leaves: datetime             # predicted departure (arrival if there's no departure)
    delay_min: float             # NJ Transit's delay at this stop, minutes

    @property
    def scheduled_arrival(self) -> datetime:
        return self.arrival - timedelta(minutes=self.delay_min)

    @property
    def scheduled_departure(self) -> datetime:
        return self.leaves - timedelta(minutes=self.delay_min)


def to_stops(rows) -> list[Stop]:
    """rows: (stop_id, stop_sequence, predicted_arrival, predicted_departure, delay_seconds) for one trip."""
    stops = []
    for stop_id, seq, arr, dep, delay_s in rows:
        if not (stop_id and str(stop_id).isdigit()) or (arr is None and dep is None):
            continue
        stops.append(Stop(int(stop_id), seq, arr or dep, dep or arr, (delay_s or 0) / 60))
    stops.sort(key=lambda s: (s.seq if s.seq is not None else 0, s.arrival))
    return stops


def stops_between(stops: list[Stop], a: Stop, b: Stop) -> int:
    if a.seq is not None and b.seq is not None:
        return b.seq - a.seq
    return stops.index(b) - stops.index(a)


def build_board(trips: dict, now: datetime, stations: dict, terminal_via: dict, predict):
    """trips: {trip_id: rows}. predict: list of (now_stop, target_stop, now_delay, stops_ahead, minutes_ahead)
    -> list of predicted delays in minutes. Returns a list of trains for the board, soonest first."""
    board, requests = [], []          # requests: (stop dict to fill in, model inputs)

    for trip_id, rows in trips.items():
        stops = to_stops(rows)
        if not stops or stops[-1].arrival < now - FINISHED_GRACE:
            continue
        passed = [s for s in stops if s.leaves <= now]
        anchor = passed[-1] if passed else stops[0]
        now_delay = max(0.0, anchor.delay_min)      # the model never saw early trains
        ahead = [s for s in stops if s.arrival > now and s is not anchor]
        if not ahead:
            continue

        train = {
            "trip_id": str(trip_id),
            "destination": stations.get(stops[-1].stop_id, str(stops[-1].stop_id)),
            "last_stop": stations.get(anchor.stop_id, str(anchor.stop_id)),
            "status": "running" if passed else "starting",
            "delay_now_minutes": round(anchor.delay_min, 1),
            "stops": [],
        }
        for s in ahead:
            entry = {
                "stop": stations.get(s.stop_id, str(s.stop_id)),
                "scheduled": s.scheduled_arrival.isoformat(),
                "official_eta": s.arrival.isoformat(),
                "official_delay_minutes": round(s.delay_min, 1),
                "model_delay_minutes": None,
                "model_eta": None,
                "approximate": False,
            }
            train["stops"].append(entry)

            target = s
            if s.stop_id in terminal_via:
                # No end-of-line arrivals in the training data: use the delay at the stop before.
                entry["approximate"] = True
                via = terminal_via[s.stop_id]
                if via == anchor.stop_id:
                    entry["model_delay_minutes"] = round(now_delay, 1)
                    entry["model_eta"] = (s.scheduled_arrival + timedelta(minutes=now_delay)).isoformat()
                    continue
                target = next((t for t in ahead if t.stop_id == via), None)
                if target is None:
                    continue
            n = stops_between(stops, anchor, target)
            minutes = (target.scheduled_arrival - anchor.scheduled_departure).total_seconds() / 60
            if anchor.stop_id in stations and target.stop_id in stations and 1 <= n <= MAX_STOPS_AHEAD and minutes > 0:
                requests.append((entry, s, (anchor.stop_id, target.stop_id, now_delay, n, minutes)))
        board.append(train)

    if requests:
        preds = predict([r[2] for r in requests])
        for (entry, stop, _), p in zip(requests, preds):
            entry["model_delay_minutes"] = round(p, 1)
            entry["model_eta"] = (stop.scheduled_arrival + timedelta(minutes=p)).isoformat()

    board.sort(key=lambda t: t["stops"][0]["official_eta"])
    return board
