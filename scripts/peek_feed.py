import sys
from collections import Counter
from google.transit import gtfs_realtime_pb2
raw = open(sys.argv[1], "rb").read()
f = gtfs_realtime_pb2.FeedMessage()
try:
    f.ParseFromString(raw)
except Exception:
    sys.exit(f"Not a GTFS-RT feed. First 300 bytes: {raw[:300]!r}")
tus = [e.trip_update for e in f.entity if e.HasField("trip_update")]
print("bytes:", len(raw), "| header ts:", f.header.timestamp, "| entities:", len(f.entity), "| trip updates:", len(tus))
print("routes:", Counter(t.trip.route_id for t in tus).most_common())
for t in tus[:2]:
    print("trip", t.trip.trip_id, "route", t.trip.route_id)
    for s in t.stop_time_update[:3]:
        print("   stop", s.stop_id, "arr", s.arrival.time, "delay", s.arrival.delay)
