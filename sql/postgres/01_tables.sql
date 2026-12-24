-- Sensor readings, alarms and the agent's own records. Kept apart from the maintenance
-- database: millions of readings a day should not share a server with work orders.
CREATE SCHEMA telemetry;
CREATE SCHEMA agent;

CREATE TABLE telemetry.reading (
    asset  text             NOT NULL,
    metric text             NOT NULL,
    at     timestamptz      NOT NULL,
    value  double precision NOT NULL,
    PRIMARY KEY (asset, metric, at) INCLUDE (value)
) PARTITION BY RANGE (at);

-- What is normal for each sensor. Refreshed by a scheduled job.
CREATE TABLE telemetry.baseline (
    asset      text             NOT NULL,
    metric     text             NOT NULL,
    mean       double precision NOT NULL,
    sd         double precision NOT NULL CHECK (sd > 0),
    updated_at timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (asset, metric)
);

CREATE TABLE telemetry.alarm (
    alarm_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset     text             NOT NULL,
    metric    text             NOT NULL,
    value     double precision NOT NULL,
    mean      double precision NOT NULL,
    sd        double precision NOT NULL,
    raised_at timestamptz      NOT NULL DEFAULT now(),
    closed_at timestamptz
);
-- A sensor that stays bad is one alarm, not one per reading.
CREATE UNIQUE INDEX alarm_one_open ON telemetry.alarm (asset) WHERE closed_at IS NULL;

CREATE TABLE agent.run (
    run_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    alarm_id      bigint NOT NULL UNIQUE REFERENCES telemetry.alarm,
    status        text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'waiting', 'decided', 'done', 'failed')),
    work_order_id int,
    decision      jsonb, -- what the person said, for a run that waited
    summary       text,
    attempts      int NOT NULL DEFAULT 0,
    leased_until  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);
CREATE INDEX run_open ON agent.run (created_at) WHERE status IN ('queued', 'running', 'decided');

CREATE TABLE agent.step (
    run_id  uuid NOT NULL REFERENCES agent.run,
    n       int  NOT NULL,
    tool    text NOT NULL,
    input   jsonb NOT NULL,
    output  jsonb NOT NULL,
    refused boolean NOT NULL DEFAULT false, -- a database rule said no
    at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, n)
);
