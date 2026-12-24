-- Runs the scheduled procedures from SQL Server Agent. Safe to run again.
-- {database} is filled in by `python -m millwright migrate`.
DECLARE @jobs TABLE (Name sysname, Command nvarchar(200), FreqSubdayType int, FreqSubdayInterval int, StartTime int);
INSERT @jobs VALUES
    (N'millwright: preventive orders',      N'EXEC maint.JobPreventiveOrders;',     1, 0,  020000), -- 02:00
    (N'millwright: cancel stale proposals', N'EXEC maint.JobCancelStaleProposals;', 4, 15, 000000), -- every 15 minutes
    (N'millwright: escalate overdue',       N'EXEC maint.JobEscalateOverdue;',      8, 1,  000000); -- every hour

DECLARE @name sysname, @command nvarchar(200), @type int, @interval int, @start int;
DECLARE job CURSOR LOCAL FAST_FORWARD FOR SELECT * FROM @jobs;
OPEN job;
FETCH NEXT FROM job INTO @name, @command, @type, @interval, @start;
WHILE @@FETCH_STATUS = 0
BEGIN
    IF EXISTS (SELECT 1 FROM msdb.dbo.sysjobs WHERE name = @name) EXEC msdb.dbo.sp_delete_job @job_name = @name;
    EXEC msdb.dbo.sp_add_job @job_name = @name;
    EXEC msdb.dbo.sp_add_jobstep @job_name = @name, @step_name = N'run', @subsystem = N'TSQL', @database_name = N'{database}',
         @command = @command, @retry_attempts = 3, @retry_interval = 1;
    EXEC msdb.dbo.sp_add_jobschedule @job_name = @name, @name = @name, @freq_type = 4, @freq_interval = 1,
         @freq_subday_type = @type, @freq_subday_interval = @interval, @active_start_time = @start;
    EXEC msdb.dbo.sp_add_jobserver @job_name = @name;
    FETCH NEXT FROM job INTO @name, @command, @type, @interval, @start;
END;
GO
