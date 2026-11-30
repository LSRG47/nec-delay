CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS raw_snapshots (
    fetched_at  TIMESTAMPTZ NOT NULL,
    feed        TEXT        NOT NULL,
    payload     BYTEA       NOT NULL
);

CREATE TABLE IF NOT EXISTS trip_updates (
    fetched_at           TIMESTAMPTZ NOT NULL,
    trip_id              TEXT        NOT NULL,
    route_id             TEXT,
    stop_id              TEXT,
    stop_sequence        INT,
    predicted_arrival    TIMESTAMPTZ,
    predicted_departure  TIMESTAMPTZ,
    delay_seconds        INT
);

CREATE TABLE IF NOT EXISTS vehicle_positions (
    fetched_at       TIMESTAMPTZ NOT NULL,
    trip_id          TEXT,
    vehicle_id       TEXT,
    lat              DOUBLE PRECISION,
    lon              DOUBLE PRECISION,
    current_stop_id  TEXT,
    current_status   TEXT
);

SELECT create_hypertable('raw_snapshots', 'fetched_at', if_not_exists => TRUE);
SELECT create_hypertable('trip_updates', 'fetched_at', if_not_exists => TRUE);
SELECT create_hypertable('vehicle_positions', 'fetched_at', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS idx_tu_trip ON trip_updates (trip_id, fetched_at DESC);
