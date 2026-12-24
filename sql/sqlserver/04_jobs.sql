-- The work of the scheduled jobs. 07_agent_jobs.sql runs these from SQL Server Agent;
-- on Azure SQL Database, which has no Agent, azure/function_app.py does.

-- Routine service that falls due within a week.
CREATE PROCEDURE maint.JobPreventiveOrders @Today date = NULL AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    SET @Today = COALESCE(@Today, CONVERT(date, SYSUTCDATETIME()));
    INSERT maint.WorkOrder (AssetId, Fault, StopsMachine, TechnicianId, DueOn, Notes)
    SELECT a.AssetId, 'service', 1, t.TechnicianId, d.DueOn, N'Routine service'
    FROM maint.Asset a
    CROSS APPLY (SELECT GREATEST(@Today, DATEADD(day, a.ServiceEveryDays, a.LastServicedOn)) AS DueOn) d
    OUTER APPLY ( -- the certified technician with the least to do
        SELECT TOP (1) c.TechnicianId
        FROM maint.Certificate c
        LEFT JOIN maint.WorkOrder o ON o.TechnicianId = c.TechnicianId AND o.Status IN ('proposed', 'approved', 'started')
        WHERE c.Kind = a.Kind AND c.ValidUntil >= d.DueOn
        GROUP BY c.TechnicianId
        ORDER BY COUNT(o.WorkOrderId), c.TechnicianId
    ) t
    WHERE d.DueOn <= DATEADD(day, 7, @Today)
      AND NOT EXISTS (SELECT 1 FROM maint.WorkOrder o
                      WHERE o.AssetId = a.AssetId AND o.Fault = 'service' AND o.Status IN ('proposed', 'approved', 'started'));
    SELECT @@ROWCOUNT AS changed;
END;
GO

-- Proposals nobody decided on for two days stop holding parts.
CREATE PROCEDURE maint.JobCancelStaleProposals @OlderThanHours int = 48 AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    UPDATE maint.WorkOrder
    SET Status = 'cancelled', ClosedAt = SYSUTCDATETIME(), Comment = CONCAT(N'No decision within ', @OlderThanHours, N' hours')
    WHERE Status = 'proposed' AND Fault <> 'service' AND CreatedAt < DATEADD(hour, -@OlderThanHours, SYSUTCDATETIME());
    SELECT @@ROWCOUNT AS changed;
END;
GO

-- Tell the planners about overdue orders, once per order.
CREATE PROCEDURE maint.JobEscalateOverdue @Today date = NULL AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    SET @Today = COALESCE(@Today, CONVERT(date, SYSUTCDATETIME()));
    DECLARE @late TABLE (WorkOrderId int, DueOn date);
    BEGIN TRANSACTION;
    UPDATE maint.WorkOrder SET EscalatedAt = SYSUTCDATETIME()
    OUTPUT inserted.WorkOrderId, inserted.DueOn INTO @late
    WHERE Status IN ('proposed', 'approved', 'started') AND DueOn < @Today AND EscalatedAt IS NULL;
    INSERT maint.Notification (Message)
    SELECT CONCAT(N'Order ', v.WorkOrderId, N' (', v.Fault, N' on ', v.Asset, N') is ', DATEDIFF(day, l.DueOn, @Today), N' days late.')
    FROM @late l JOIN maint.OrderView v ON v.WorkOrderId = l.WorkOrderId;
    COMMIT;
    SELECT COUNT(*) AS changed FROM @late;
END;
GO

-- The agent gets seven procedures and nothing else: no tables, no jobs.
GRANT EXECUTE ON maint.AssetInfo       TO maintenance_agent;
GRANT EXECUTE ON maint.AssetHistory    TO maintenance_agent;
GRANT EXECUTE ON maint.FindParts       TO maintenance_agent;
GRANT EXECUTE ON maint.FindTechnicians TO maintenance_agent;
GRANT EXECUTE ON maint.OpenWorkOrder   TO maintenance_agent;
GRANT EXECUTE ON maint.SetStatus       TO maintenance_agent;
GRANT EXECUTE ON maint.Decisions       TO maintenance_agent;
GRANT SELECT, EXECUTE ON SCHEMA::maint TO maintenance_app;
GO
