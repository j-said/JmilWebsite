CREATE TABLE IF NOT EXISTS sensors (
    sensor_id        text PRIMARY KEY,
    drone_id         text NOT NULL,
    sensor_type      text NOT NULL CHECK (sensor_type IN ('altitude', 'battery', 'airspeed', 'camera')),
    unit             text NOT NULL,
    first_seen_at    timestamptz NOT NULL DEFAULT now(),
    last_measured_at timestamptz NOT NULL,
    last_value       double precision NOT NULL,
    last_status      text NOT NULL,
    last_flags       jsonb NOT NULL DEFAULT '[]',
    last_lat         double precision,
    last_lon         double precision,
    last_object_key  text
);

CREATE TABLE IF NOT EXISTS measurements (
    sensor_id         text NOT NULL REFERENCES sensors (sensor_id),
    measured_at       timestamptz NOT NULL,
    sensor_type       text NOT NULL CHECK (sensor_type IN ('altitude', 'battery', 'airspeed', 'camera')),
    drone_id          text NOT NULL,
    value             double precision NOT NULL,
    unit              text NOT NULL,
    raw_value         double precision NOT NULL,
    raw_unit          text NOT NULL,
    delta             double precision,
    status            text NOT NULL CHECK (status IN ('ok', 'warning', 'anomaly')),
    flags             jsonb NOT NULL DEFAULT '[]',
    lat               double precision NOT NULL,
    lon               double precision NOT NULL,
    object_key        text,
    extra             jsonb NOT NULL DEFAULT '{}',
    mavlink           jsonb,
    transport         text NOT NULL DEFAULT 'http',
    source_message_id text NOT NULL,
    processed_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sensor_id, measured_at)
);

CREATE INDEX IF NOT EXISTS measurements_drone_time ON measurements (drone_id, measured_at DESC);

CREATE INDEX IF NOT EXISTS measurements_issues ON measurements (measured_at DESC) WHERE status <> 'ok';
