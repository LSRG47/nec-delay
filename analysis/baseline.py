"""Predict how late an NJ Transit NEC train will be at a stop further down the line.

Task: a train has just left stop k with a known delay. Predict its delay at stop k+h (h = 1..5 stops ahead).
Compares two baselines against a gradient-boosted model, using a time-based train/test split.
"""
import glob

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error

MAX_AHEAD = 5
TEST_START = "2019-10-01"   # train on everything before, test on Oct 2019 - Feb 2020
TEST_END = "2020-03-01"     # stop before COVID changed ridership and schedules

# 1. Load the monthly files only (skip the "invalid_trains" file)
files = sorted(f for f in glob.glob("data/historical/*.csv") if "invalid" not in f)
df = pd.concat((pd.read_csv(f) for f in files), ignore_index=True)

# 2. Keep NJ Transit NEC trains with real (not estimated) arrival times
df = df[(df["line"] == "Northeast Corrdr") & (df["type"] == "NJ Transit") & (df["status"] == "departed")]
df = df.dropna(subset=["delay_minutes", "to_id", "stop_sequence"])
df["scheduled_time"] = pd.to_datetime(df["scheduled_time"])
df = df.sort_values(["date", "train_id", "stop_sequence"])
print(f"NEC NJ Transit stop arrivals: {len(df):,}")

# 3. Build (current stop -> stop h ahead) pairs within each trip
trip = df.groupby(["date", "train_id"], sort=False)
pairs = []
for h in range(1, MAX_AHEAD + 1):
    ahead = trip[["to_id", "scheduled_time", "delay_minutes"]].shift(-h)
    p = pd.DataFrame({
        "date": df["date"].values,
        "now_stop": df["to_id"].values,
        "now_delay": df["delay_minutes"].values,
        "now_time": df["scheduled_time"].values,
        "target_stop": ahead["to_id"].values,
        "target_time": ahead["scheduled_time"].values,
        "target_delay": ahead["delay_minutes"].values,
        "stops_ahead": h,
    })
    pairs.append(p.dropna())
data = pd.concat(pairs, ignore_index=True)

# 4. Features
data["minutes_ahead"] = (data["target_time"] - data["now_time"]).dt.total_seconds() / 60
data["hour"] = data["now_time"].dt.hour
data["weekday"] = data["now_time"].dt.dayofweek
data["month"] = data["now_time"].dt.month
FEATURES = ["now_delay", "stops_ahead", "minutes_ahead", "now_stop", "target_stop", "hour", "weekday", "month"]
CATEGORICAL = [FEATURES.index(c) for c in ["now_stop", "target_stop"]]
data["now_stop"] = data["now_stop"].astype(int)
data["target_stop"] = data["target_stop"].astype(int)

# 5. Time-based split: never train on the future
train = data[data["now_time"] < TEST_START]
test = data[(data["now_time"] >= TEST_START) & (data["now_time"] < TEST_END)]
print(f"Train pairs: {len(train):,}   Test pairs: {len(test):,}")

# 6. Baselines and model
y = test["target_delay"]
results = {
    "Schedule only (predict 0 min late)": mean_absolute_error(y, np.zeros(len(y))),
    "Carry forward (same delay as now)": mean_absolute_error(y, test["now_delay"]),
}
model = HistGradientBoostingRegressor(
    loss="absolute_error", max_iter=300, learning_rate=0.1,
    categorical_features=CATEGORICAL, random_state=0,
)
model.fit(train[FEATURES], train["target_delay"])
results["Gradient boosting"] = mean_absolute_error(y, model.predict(test[FEATURES]))

# 7. Report
print("\nMean absolute error on the test period (minutes):")
best_baseline = min(v for k, v in results.items() if k != "Gradient boosting")
for name, mae in results.items():
    print(f"  {name:38s} {mae:6.3f}")
gain = 100 * (best_baseline - results["Gradient boosting"]) / best_baseline
print(f"\nModel vs best baseline: {gain:.1f}% lower error")

# 8. Where does the model help most?
test = test.assign(pred=model.predict(test[FEATURES]))
print("\nError by stops ahead (minutes):")
for h, g in test.groupby("stops_ahead"):
    cf = mean_absolute_error(g["target_delay"], g["now_delay"])
    md = mean_absolute_error(g["target_delay"], g["pred"])
    print(f"  {h} stops ahead: carry-forward {cf:.3f}   model {md:.3f}   ({100*(cf-md)/cf:.0f}% better)")

# 9. Save the model for the API
import os, joblib
os.makedirs("models", exist_ok=True)
stations = df.drop_duplicates("to_id").set_index("to_id")["to"]
joblib.dump({
    "model": model,
    "features": FEATURES,
    "stations": {int(k): v for k, v in stations.items()},
    "test_mae": round(results["Gradient boosting"], 3),
}, "models/delay_model.joblib")
print("Saved models/delay_model.joblib")

# 10. Typical trip between each pair of stations, so the API can fill in stops/minutes itself
seg = (data.groupby(["now_stop", "target_stop"])
           .agg(stops_ahead=("stops_ahead", lambda s: int(s.mode().iloc[0])),
                minutes_ahead=("minutes_ahead", "median"),
                trips=("stops_ahead", "size"))
           .reset_index())
seg = seg[seg["trips"] >= 20]   # ignore rare pairs (e.g. one-off reroutes)
bundle = joblib.load("models/delay_model.joblib")
bundle["segments"] = {(int(r.now_stop), int(r.target_stop)): (int(r.stops_ahead), float(r.minutes_ahead))
                      for r in seg.itertuples()}
joblib.dump(bundle, "models/delay_model.joblib")
print(f"Saved {len(bundle['segments'])} station pairs for the API")

# 10. Typical trip between each pair of stations, so the API can fill in stops/minutes itself
seg = (data.groupby(["now_stop", "target_stop"])
           .agg(stops_ahead=("stops_ahead", lambda s: int(s.mode().iloc[0])),
                minutes_ahead=("minutes_ahead", "median"),
                trips=("stops_ahead", "size"))
           .reset_index())
seg = seg[seg["trips"] >= 20]   # ignore rare pairs (e.g. one-off reroutes)
bundle = joblib.load("models/delay_model.joblib")
bundle["segments"] = {(int(r.now_stop), int(r.target_stop)): (int(r.stops_ahead), float(r.minutes_ahead))
                      for r in seg.itertuples()}
joblib.dump(bundle, "models/delay_model.joblib")
print(f"Saved {len(bundle['segments'])} station pairs for the API")
