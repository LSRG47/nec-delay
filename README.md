# NEC Delay

Predicts train delays for NJ Transit's Northeast Corridor using live data, and tracks how the predictions compare to official arrival times.

![Website screenshot](docs/screenshot.png)

![CI](https://github.com/LSRG47/nec-delay/actions/workflows/ci.yml/badge.svg)

**Status:** In progress. Live pipeline and prediction API working; cloud deployment next.

## Results
Task: a train just left a station with a known delay. How late will it be 1 to 16 stops later?

Trained on Mar 2018 – Sep 2019 NJ Transit NEC trips, tested on Oct 2019 – Feb 2020 (time-based split, stopped before COVID schedule changes).

| Prediction method | Mean absolute error |
|---|---|
| Schedule only (assume on time) | 4.39 min |
| Carry forward (stays as late as now) | 2.57 min |
| **Gradient-boosted model** | **2.01 min (22% better than carry-forward)** |

The improvement holds at every distance: 20–25% better than carry-forward from 1 to 13 stops ahead (15% at 14). Trained on 2.5M station-to-station pairs, tested on 651K.

## Architecture
```
GTFS-realtime feed --> poller (every 30s) --> TimescaleDB (raw snapshots, trip updates, vehicle positions)
Historical trips --> training script --> saved model --> FastAPI (/predict, /stations, /live/summary)
```
- **Poller:** Python, retries with backoff, saves raw feed bytes so data can be reprocessed if parsing changes
- **Database:** PostgreSQL + TimescaleDB hypertables, in Docker
- **Model:** scikit-learn HistGradientBoosting on current delay, stations, stops/minutes ahead, hour, weekday, month
- **API:** FastAPI; looks up typical stops and travel time between two stations, so users only enter stations and current delay
- **Frontend:** React + TypeScript (Vite); pick two stations and the current delay to get a prediction
- **Tests:** pytest (fake model + hand-built feed, no network or database needed), run on every push with GitHub Actions

## Problems I hit
- Origin stops report `arrival = 0`, which means "not provided," not 1970. The poller treats 0 as missing.
- The live feed still includes trips whose stop times are hours in the past, so they need filtering before computing delays.
- The feed often doesn't change between 30-second polls, which creates duplicate rows. The poller now skips snapshots whose feed timestamp hasn't changed.
- The historical dataset has a non-month `invalid_trains` file and `estimated` rows that aren't real arrivals; both are excluded.
- The first API version trusted user-entered "stops ahead," so impossible inputs were accepted. It now looks those up from the schedule.
- The historical data comes from departure boards. At end-of-line stations (Trenton, New York Penn), trains ending their trip never "depart," so only estimated arrival times exist there. Trips ending at a terminal are predicted from the stop just before it and labeled as estimates.

## Run it locally
```bash
docker compose up -d                 # database + live poller
python analysis/baseline.py          # train and save the model (needs the Kaggle data in data/historical/)
uvicorn api.main:app --reload        # API docs at http://localhost:8000/docs
python -m pytest -v                  # tests
cd frontend && npm install && npm run dev   # website at http://localhost:5173
```

## Data
- Historical: [NJ Transit + Amtrak (NEC) Rail Performance](https://www.kaggle.com/datasets/pranavbadami/nj-transit-amtrak-nec-performance) (Kaggle)
- Live: GTFS-realtime commuter rail feeds (MTA LIRR now; NJ Transit once developer access is approved)
