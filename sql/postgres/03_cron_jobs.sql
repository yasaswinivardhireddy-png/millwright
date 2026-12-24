-- Needs the pg_cron extension. cron.schedule replaces a job that has the same name.
CREATE EXTENSION IF NOT EXISTS pg_cron;
SELECT cron.schedule('partitions', '10 0 * * *', 'CALL telemetry.maintain_partitions()');
SELECT cron.schedule('baselines', '20 * * * *', 'CALL telemetry.refresh_baselines()');
