"""NEC Delay prediction API.

Run:  uvicorn api.main:app --reload
Docs: http://localhost:8000/docs
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import joblib
import pandas as pd
import psycopg
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from api.live_board import build_board

MODEL_PATH = os.environ.get("MODEL_PATH", "models/delay_model.joblib")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://nec:nec@localhost:5432/necdelay")
NY = ZoneInfo("America/New_York")

bundle = joblib.load(MODEL_PATH)
model = bundle["model"]
FEATURES = bundle["features"]
STATIONS = bundle["stations"]           # {station_id: station_name}
NAME_TO_ID = {name.lower(): sid for sid, name in STATIONS.items()}
SEGMENTS = bundle.get("segments", {})   # {(from_id, to_id): (typical stops ahead, typical minutes)}

# The historical data has no real arrivals at end-of-line stations (trains never "depart" their last stop),
# so trips ending there are predicted from the stop just before, plus that stop's typical last hop.
TERMINAL_VIA_NAMES = {"trenton": "hamilton", "new york penn station": "secaucus upper lvl"}
TERMINAL_VIA = {NAME_TO_ID[t]: NAME_TO_ID[v] for t, v in TERMINAL_VIA_NAMES.items()
                if t in NAME_TO_ID and v in NAME_TO_ID}
LAST_HOP_MINUTES = {"trenton": 6.0, "new york penn station": 10.0}   # scheduled, roughly

app = FastAPI(title="NEC Delay", description="Predict NJ Transit Northeast Corridor train delays.")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(","), allow_methods=["GET"], allow_headers=["*"])


def station_id(value: str) -> int:
    """Accept either a numeric station id or a station name like 'Edison'."""
    if value.isdigit() and int(value) in STATIONS:
        return int(value)
    sid = NAME_TO_ID.get(value.lower())
    if sid is None:
        raise HTTPException(404, f"Unknown station '{value}'. See /stations for valid names.")
    return sid


def model_predict_many(requests) -> list[float]:
    """requests: (now_stop, target_stop, now_delay, stops_ahead, minutes_ahead) tuples, predicted in one batch."""
    now = datetime.now(NY)
    rows = pd.DataFrame([{
        "now_delay": now_delay,
        "stops_ahead": stops_ahead,
        "minutes_ahead": minutes_ahead,
        "now_stop": now_id,
        "target_stop": target_id,
        "hour": now.hour,
        "weekday": now.weekday(),
        "month": now.month,
    } for now_id, target_id, now_delay, stops_ahead, minutes_ahead in requests])[FEATURES]
    return [max(0.0, float(p)) for p in model.predict(rows)]


def model_predict(now_id: int, target_id: int, now_delay: float, stops_ahead: int, minutes_ahead: float) -> float:
    return model_predict_many([(now_id, target_id, now_delay, stops_ahead, minutes_ahead)])[0]


@app.get("/", include_in_schema=False)
def root():
    """Send visitors at the bare URL to the interactive docs."""
    return RedirectResponse("/docs")


@app.get("/health")
def health():
    return {"ok": True, "model_test_mae_minutes": bundle["test_mae"]}


@app.get("/stations")
def stations():
    return [{"id": sid, "name": name} for sid, name in sorted(STATIONS.items(), key=lambda s: s[1])]


@app.get("/destinations")
def destinations(from_stop: str = Query(..., description="Station the train just left (name or id)")):
    """Stations we can predict for, starting from this one, nearest first."""
    fid = station_id(from_stop)
    found = [{"id": t, "name": STATIONS[t], "stops_ahead": v[0], "approximate": False}
             for (f, t), v in SEGMENTS.items() if f == fid]
    have = {d["id"] for d in found}
    for term, via in TERMINAL_VIA.items():
        if term in have or term == fid:
            continue
        if via == fid:
            found.append({"id": term, "name": STATIONS[term], "stops_ahead": 1, "approximate": True})
        elif (fid, via) in SEGMENTS:
            found.append({"id": term, "name": STATIONS[term], "stops_ahead": SEGMENTS[(fid, via)][0] + 1,
                          "approximate": True})
    return sorted(found, key=lambda d: d["stops_ahead"])


@app.get("/predict")
def predict(
    now_stop: str = Query(..., description="Station the train just left (name or id)"),
    target_stop: str = Query(..., description="Station you want the delay for (name or id)"),
    now_delay: float = Query(..., ge=0, le=180, description="Minutes late right now"),
    stops_ahead: int | None = Query(None, ge=1, le=16, description="Optional: filled in from the schedule if left blank"),
    minutes_ahead: float | None = Query(None, gt=0, le=180, description="Optional: filled in from the schedule if left blank"),
):
    now_id, target_id = station_id(now_stop), station_id(target_stop)
    approximate = False

    if (now_id, target_id) not in SEGMENTS and target_id in TERMINAL_VIA and stops_ahead is None:
        # End-of-line trip: predict the delay at the stop before the terminal instead.
        via = TERMINAL_VIA[target_id]
        last_hop = LAST_HOP_MINUTES[STATIONS[target_id].lower()]
        approximate = True
        if via == now_id:
            predicted, stops_ahead, minutes_ahead = now_delay, 1, last_hop
        elif (now_id, via) in SEGMENTS:
            via_stops, via_minutes = SEGMENTS[(now_id, via)]
            predicted = model_predict(now_id, via, now_delay, via_stops, via_minutes)
            stops_ahead, minutes_ahead = via_stops + 1, via_minutes + last_hop
        else:
            raise HTTPException(404, "No prediction available for this pair. "
                                     "Pick a station further along in the direction of travel.")
    else:
        if stops_ahead is None or minutes_ahead is None:
            typical = SEGMENTS.get((now_id, target_id))
            if typical is None:
                raise HTTPException(404, "No prediction available for this pair. "
                                         "Pick a station further along in the direction of travel.")
            stops_ahead = stops_ahead or typical[0]
            minutes_ahead = minutes_ahead or typical[1]
        predicted = model_predict(now_id, target_id, now_delay, stops_ahead, minutes_ahead)

    return {
        "from": STATIONS[now_id],
        "to": STATIONS[target_id],
        "stops_ahead": stops_ahead,
        "scheduled_minutes": round(minutes_ahead, 1),
        "delay_now_minutes": now_delay,
        "predicted_delay_minutes": round(predicted, 1),
        "carry_forward_guess_minutes": now_delay,
        "approximate": approximate,
    }


@app.get("/live/summary")
def live_summary():
    """What the poller saw in its most recent snapshot."""
    with psycopg.connect(DATABASE_URL) as conn:
        row = conn.execute(
            """SELECT fetched_at, COUNT(*) AS stop_updates, COUNT(DISTINCT trip_id) AS trains
               FROM trip_updates
               WHERE fetched_at = (SELECT MAX(fetched_at) FROM trip_updates)
               GROUP BY fetched_at"""
        ).fetchone()
    if row is None:
        return {"message": "No live data yet. Is the poller running?"}
    return {"latest_snapshot": row[0].isoformat(), "stop_updates": row[1], "trains": row[2]}


NEC_ROUTE = "10"   # NJ Transit routes.txt


@app.get("/live/trains")
def live_trains():
    """Every NEC train in the latest snapshot: NJ Transit's delay and the model's for each stop ahead."""
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute(
            """SELECT fetched_at, trip_id, stop_id, stop_sequence, predicted_arrival, predicted_departure, delay_seconds
               FROM trip_updates
               WHERE route_id = %s
                 AND fetched_at = (SELECT MAX(fetched_at) FROM trip_updates
                                   WHERE route_id = %s AND fetched_at > NOW() - INTERVAL '5 minutes')""",
            (NEC_ROUTE, NEC_ROUTE),
        ).fetchall()
    if not rows:
        return {"snapshot": None, "trains": []}
    trips: dict[str, list] = {}
    for _, trip_id, *stop in rows:
        trips.setdefault(trip_id, []).append(tuple(stop))
    snapshot = rows[0][0]
    return {
        "snapshot": snapshot.isoformat(),
        "trains": build_board(trips, snapshot, STATIONS, TERMINAL_VIA, model_predict_many),
    }
