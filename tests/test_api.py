"""API tests using a tiny fake model, so they run anywhere in seconds."""
import os

import joblib
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sklearn.ensemble import HistGradientBoostingRegressor

FEATURES = ["now_delay", "stops_ahead", "minutes_ahead", "now_stop", "target_stop", "hour", "weekday", "month"]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    rng = np.random.default_rng(0)
    X = pd.DataFrame({
        "now_delay": rng.uniform(0, 20, 200),
        "stops_ahead": rng.integers(1, 6, 200),
        "minutes_ahead": rng.uniform(3, 30, 200),
        "now_stop": rng.integers(1, 6, 200),
        "target_stop": rng.integers(1, 6, 200),
        "hour": rng.integers(0, 24, 200),
        "weekday": rng.integers(0, 7, 200),
        "month": rng.integers(1, 13, 200),
    })
    y = X["now_delay"] + rng.normal(0, 1, 200)
    model = HistGradientBoostingRegressor(max_iter=20).fit(X[FEATURES], y)
    path = tmp_path_factory.mktemp("model") / "model.joblib"
    joblib.dump({
        "model": model,
        "features": FEATURES,
        "stations": {1: "Metuchen", 2: "Edison", 3: "New Brunswick", 4: "Hamilton", 5: "Trenton"},
        "test_mae": 2.0,
        "segments": {(1, 3): (2, 9.0), (1, 4): (5, 30.0)},
    }, path)
    os.environ["MODEL_PATH"] = str(path)
    from api.main import app
    return TestClient(app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_stations_sorted_by_name(client):
    names = [s["name"] for s in client.get("/stations").json()]
    assert names == sorted(names)


def test_predict_fills_in_schedule(client):
    r = client.get("/predict", params={"now_stop": "Metuchen", "target_stop": "New Brunswick", "now_delay": 4})
    assert r.status_code == 200
    body = r.json()
    assert body["stops_ahead"] == 2
    assert body["scheduled_minutes"] == 9.0
    assert body["predicted_delay_minutes"] >= 0
    assert body["approximate"] is False


def test_station_names_are_case_insensitive(client):
    r = client.get("/predict", params={"now_stop": "metuchen", "target_stop": "new brunswick", "now_delay": 4})
    assert r.status_code == 200


def test_unknown_station_is_404(client):
    r = client.get("/predict", params={"now_stop": "Hogwarts", "target_stop": "Edison", "now_delay": 4})
    assert r.status_code == 404


def test_wrong_direction_is_404(client):
    r = client.get("/predict", params={"now_stop": "New Brunswick", "target_stop": "Metuchen", "now_delay": 4})
    assert r.status_code == 404


def test_negative_delay_rejected(client):
    r = client.get("/predict", params={"now_stop": "Metuchen", "target_stop": "New Brunswick", "now_delay": -5})
    assert r.status_code == 422


def test_destinations_include_end_of_line_estimate(client):
    r = client.get("/destinations", params={"from_stop": "Metuchen"})
    assert r.status_code == 200
    dests = r.json()
    assert [d["name"] for d in dests] == ["New Brunswick", "Hamilton", "Trenton"]
    assert dests[-1]["approximate"] is True
    assert dests[-1]["stops_ahead"] == 6


def test_end_of_line_prediction_goes_through_stop_before(client):
    r = client.get("/predict", params={"now_stop": "Metuchen", "target_stop": "Trenton", "now_delay": 4})
    assert r.status_code == 200
    body = r.json()
    assert body["approximate"] is True
    assert body["stops_ahead"] == 6


def test_last_hop_to_terminal_carries_delay_forward(client):
    r = client.get("/predict", params={"now_stop": "Hamilton", "target_stop": "Trenton", "now_delay": 7})
    assert r.status_code == 200
    assert r.json()["predicted_delay_minutes"] == 7


def test_terminal_without_route_is_404(client):
    r = client.get("/predict", params={"now_stop": "Edison", "target_stop": "Trenton", "now_delay": 4})
    assert r.status_code == 404
