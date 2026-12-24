-- Readings arrive in batches. Sending a batch twice is harmless.
CREATE PROCEDURE telemetry.ingest(readings jsonb) LANGUAGE sql AS $$
    INSERT INTO telemetry.reading (asset, metric, at, value)
    SELECT asset, metric, at, value
    FROM jsonb_to_recordset(readings) AS r(asset text, metric text, at timestamptz, value double precision)
    ON CONFLICT DO NOTHING;
$$;

-- Raises an alarm when a sensor's last three readings are all more than four standard
-- deviations from normal. One wild reading is noise. Runs once per batch, not per row.
CREATE FUNCTION telemetry.raise_alarms() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    WITH sensor AS (
        SELECT DISTINCT asset, metric FROM new_rows
    ), bad AS (
        SELECT s.asset, s.metric, avg(r.value) AS value, b.mean, b.sd, max(r.at) AS at
        FROM sensor s
        JOIN telemetry.baseline b USING (asset, metric)
        CROSS JOIN LATERAL (
            SELECT value, at FROM telemetry.reading
            WHERE asset = s.asset AND metric = s.metric ORDER BY at DESC LIMIT 3
        ) r
        GROUP BY s.asset, s.metric, b.mean, b.sd
        HAVING count(*) = 3 AND bool_and(abs(r.value - b.mean) > 4 * b.sd)
    ), alarm AS (
        INSERT INTO telemetry.alarm (asset, metric, value, mean, sd, raised_at)
        SELECT DISTINCT ON (asset) asset, metric, value, mean, sd, at -- the sensor that is furthest off
        FROM bad ORDER BY asset, abs(value - mean) / sd DESC
        ON CONFLICT DO NOTHING
        RETURNING alarm_id
    )
    INSERT INTO agent.run (alarm_id) SELECT alarm_id FROM alarm;
    IF FOUND THEN PERFORM pg_notify('agent_run', ''); END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER reading_raise_alarms AFTER INSERT ON telemetry.reading
    REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION telemetry.raise_alarms();

-- How far each sensor of a machine is from normal, in standard deviations.
CREATE FUNCTION telemetry.sensor_summary(p_asset text, p_readings int DEFAULT 3)
RETURNS TABLE (metric text, now_value numeric, normal numeric, sds_from_normal numeric) LANGUAGE sql STABLE AS $$
    SELECT b.metric, round(avg(r.value)::numeric, 1), round(b.mean::numeric, 1), round((avg(r.value - b.mean) / b.sd)::numeric, 1)
    FROM telemetry.baseline b
    CROSS JOIN LATERAL (
        SELECT value FROM telemetry.reading r
        WHERE r.asset = b.asset AND r.metric = b.metric ORDER BY at DESC LIMIT p_readings
    ) r
    WHERE b.asset = p_asset
    GROUP BY b.metric, b.mean, b.sd
    ORDER BY b.metric;
$$;

-- Scheduled: partitions for the coming days, and none older than we keep.
CREATE PROCEDURE telemetry.maintain_partitions(days_ahead int DEFAULT 7, keep_days int DEFAULT 90) LANGUAGE plpgsql AS $$
DECLARE
    d date;
    old text;
BEGIN
    FOR d IN SELECT generate_series(current_date - 1, current_date + days_ahead, interval '1 day')::date LOOP
        EXECUTE format('CREATE TABLE IF NOT EXISTS telemetry.reading_%s PARTITION OF telemetry.reading FOR VALUES FROM (%L) TO (%L)',
                       to_char(d, 'YYYYMMDD'), d::timestamp AT TIME ZONE 'UTC', (d + 1)::timestamp AT TIME ZONE 'UTC');
    END LOOP;
    FOR old IN
        SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
        WHERE i.inhparent = 'telemetry.reading'::regclass AND c.relname < 'reading_' || to_char(current_date - keep_days, 'YYYYMMDD')
    LOOP
        EXECUTE format('DROP TABLE telemetry.%I', old); -- instant; DELETE would leave millions of dead rows
    END LOOP;
END $$;

-- Scheduled: learn what is normal from the last week, leaving out the hours around alarms.
CREATE PROCEDURE telemetry.refresh_baselines() LANGUAGE sql AS $$
    INSERT INTO telemetry.baseline (asset, metric, mean, sd)
    SELECT r.asset, r.metric, avg(r.value), stddev_samp(r.value)
    FROM telemetry.reading r
    WHERE r.at > now() - interval '7 days'
      AND NOT EXISTS (SELECT 1 FROM telemetry.alarm a
                      WHERE a.asset = r.asset AND r.at BETWEEN a.raised_at - interval '1 hour' AND coalesce(a.closed_at, now()))
    GROUP BY r.asset, r.metric
    HAVING count(*) >= 100 AND stddev_samp(r.value) > 0
    ON CONFLICT (asset, metric) DO UPDATE SET mean = excluded.mean, sd = excluded.sd, updated_at = now();
$$;
