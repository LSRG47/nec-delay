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

MODEL_PATH = os.environ.get("MODEL_PATH", "models/delay_model.joblib")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://nec:nec@localhost:5432/necdelay")
NY = ZoneInfo("America/New_York")

bundle = joblib.load(MODEL_PATH)
model = bundle["model"]
FEATURES = bundle["features"]
STATIONS = bundle["stations"]          # {station_id: station_name}
NAME_TO_ID = {name.lower(): sid for sid, name in STATIONS.items()}
SEGMENTS = bundle.get("segments", {})   # {(from_id, to_id): (typical stops ahead, typical minutes)}

app = FastAPI(title="NEC Delay", description="Predict NJ Transit Northeast Corridor train delays.")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["GET"], allow_headers=["*"])


def station_id(value: str) -> int:
    """Accept either a numeric station id or a station name like 'Edison'."""
    if value.isdigit() and int(value) in STATIONS:
        return int(value)
    sid = NAME_TO_ID.get(value.lower())
    if sid is None:
        raise HTTPException(404, f"Unknown station '{value}'. See /stations for valid names.")
    return sid


@app.get("/health")
def health():
    return {"ok": True, "model_test_mae_minutes": bundle["test_mae"]}


@app.get("/stations")
def stations():
    return [{"id": sid, "name": name} for sid, name in sorted(STATIONS.items(), key=lambda s: s[1])]


@app.get("/predict")
def predict(
    now_stop: str = Query(..., description="Station the train just left (name or id)"),
    target_stop: str = Query(..., description="Station you want the delay for (name or id)"),
    now_delay: float = Query(..., ge=0, le=180, description="Minutes late right now"),
    stops_ahead: int | None = Query(None, ge=1, le=5, description="Optional: filled in from the schedule if left blank"),
    minutes_ahead: float | None = Query(None, gt=0, le=180, description="Optional: filled in from the schedule if left blank"),
):
    now_id, target_id = station_id(now_stop), station_id(target_stop)
    if stops_ahead is None or minutes_ahead is None:
        typical = SEGMENTS.get((now_id, target_id))
        if typical is None:
            raise HTTPException(404, "No regular NEC service goes from the first station to the second "
                                     "within 5 stops. Check the direction and spelling.")
        stops_ahead = stops_ahead or typical[0]
        minutes_ahead = minutes_ahead or typical[1]
    now = datetime.now(NY)
    row = pd.DataFrame([{
        "now_delay": now_delay,
        "stops_ahead": stops_ahead,
        "minutes_ahead": minutes_ahead,
        "now_stop": now_id,
        "target_stop": target_id,
        "hour": now.hour,
        "weekday": now.weekday(),
        "month": now.month,
    }])[FEATURES]
    predicted = max(0.0, float(model.predict(row)[0]))
    return {
        "from": STATIONS[row.at[0, "now_stop"]],
        "to": STATIONS[row.at[0, "target_stop"]],
        "stops_ahead": stops_ahead,
        "scheduled_minutes": round(minutes_ahead, 1),
        "delay_now_minutes": now_delay,
        "predicted_delay_minutes": round(predicted, 1),
        "carry_forward_guess_minutes": now_delay,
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
