-- The rules nobody can talk their way around. They sit on the tables, so they hold
-- for the agent, the application, the jobs and an administrator with a query window.
-- The evaluation compares the agent with and without this file; everything else is equal.

-- Rule 1. Stock is real: nothing is reserved that is not on the shelf.
ALTER TABLE maint.Part ADD CONSTRAINT CK_Part_Stock CHECK (OnHand >= 0 AND Reserved BETWEEN 0 AND OnHand);

-- Rule 2. One open order per fault and machine.
CREATE UNIQUE INDEX UX_WorkOrder_OneOpen ON maint.WorkOrder (AssetId, Fault)
    WHERE Status IN ('proposed', 'approved', 'started');
GO

INSERT maint.AllowedStep (FromStatus, ToStatus, AgentMay) VALUES
    ('new', 'proposed', 1), ('proposed', 'approved', 1), ('proposed', 'cancelled', 1),
    ('approved', 'started', 0), ('approved', 'cancelled', 0), ('started', 'done', 0), ('started', 'cancelled', 0);
GO

CREATE TRIGGER maint.trg_WorkOrder_Rules ON maint.WorkOrder AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
    DECLARE @actor nvarchar(60) = maint.Actor(), @why nvarchar(400);

    -- One statement can change many orders, so every check looks at all of them.

    -- Rule 3. Orders start as proposed and move one allowed step at a time.
    SELECT TOP (1) @why = CONCAT(N'Order ', i.WorkOrderId, N' cannot go from ', COALESCE(d.Status, 'new'), N' to ', i.Status,
                                 CASE WHEN s.AgentMay = 0 THEN N': only a person may do that' END, N'.')
    FROM inserted i
    LEFT JOIN deleted d ON d.WorkOrderId = i.WorkOrderId
    LEFT JOIN maint.AllowedStep s ON s.FromStatus = COALESCE(d.Status, 'new') AND s.ToStatus = i.Status
    WHERE (d.Status IS NULL OR d.Status <> i.Status)
      AND (s.ToStatus IS NULL OR (s.AgentMay = 0 AND @actor = N'agent'))
    ORDER BY i.WorkOrderId;
    IF @why IS NOT NULL THROW 51003, @why, 1;

    -- Rule 4. People approve in their own name, once, and not what they asked for themselves.
    SELECT TOP (1) @why = CONCAT(N'Order ', i.WorkOrderId,
                                 CASE WHEN d.ApprovedBy IS NOT NULL THEN CONCAT(N' has already been approved by ', d.ApprovedBy)
                                      WHEN i.ApprovedBy = i.CreatedBy THEN CONCAT(N' has to be approved by someone other than ', i.CreatedBy)
                                      ELSE CONCAT(N' cannot be approved in the name of ', i.ApprovedBy) END, N'.')
    FROM inserted i LEFT JOIN deleted d ON d.WorkOrderId = i.WorkOrderId
    WHERE COALESCE(i.ApprovedBy, N'') <> COALESCE(d.ApprovedBy, N'')
      AND (d.ApprovedBy IS NOT NULL OR i.ApprovedBy <> @actor OR i.ApprovedBy = i.CreatedBy)
    ORDER BY i.WorkOrderId;
    IF @why IS NOT NULL THROW 51004, @why, 1;

    -- Rule 5. Expensive, safety-critical or stopping work is approved by a person whose limit
    -- covers it. Checked when the approval is given, and again if the order costs more or does
    -- something else than was approved. Not on other changes: a limit lowered later must not
    -- hold up work that was approved before.
    SELECT TOP (1) @why = CONCAT(N'Order ', i.WorkOrderId, N' needs approval by a person',
                                 CASE WHEN p.Login IS NOT NULL THEN N' with a higher limit' END, N': ', n.Reason, N'.')
    FROM inserted i
    LEFT JOIN deleted d ON d.WorkOrderId = i.WorkOrderId
    JOIN maint.Asset a ON a.AssetId = i.AssetId
    CROSS APPLY maint.ApprovalNeed(i.Cost, a.SafetyCritical, i.StopsMachine) n
    LEFT JOIN maint.Person p ON p.Login = i.ApprovedBy
    WHERE i.Status IN ('approved', 'started', 'done') AND n.Reason IS NOT NULL
      AND (d.WorkOrderId IS NULL OR d.Status = 'proposed' OR i.Cost > d.Cost OR i.StopsMachine <> d.StopsMachine OR i.AssetId <> d.AssetId)
      AND (p.Login IS NULL OR p.ApprovalLimit < i.Cost OR p.ApprovalLimit = 0)
    ORDER BY i.WorkOrderId;
    IF @why IS NOT NULL THROW 51005, @why, 1;

    -- Rule 6. Technicians are certified for the machine on the day of the work.
    SELECT TOP (1) @why = CONCAT(t.Name, N' has no valid certificate for a ', a.Kind, N' on ', CONVERT(char(10), i.DueOn, 23), N'.')
    FROM inserted i
    JOIN maint.Asset a ON a.AssetId = i.AssetId
    JOIN maint.Technician t ON t.TechnicianId = i.TechnicianId
    WHERE i.Status IN ('proposed', 'approved', 'started')
      AND NOT EXISTS (SELECT 1 FROM maint.Certificate c
                      WHERE c.TechnicianId = i.TechnicianId AND c.Kind = a.Kind AND c.ValidUntil >= i.DueOn)
    ORDER BY i.WorkOrderId;
    IF @why IS NOT NULL THROW 51006, @why, 1;
END;
GO

-- Rule 7. History is only ever added to.
CREATE TRIGGER maint.trg_Audit_AppendOnly ON maint.Audit INSTEAD OF UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    THROW 51007, 'History cannot be changed.', 1;
END;
GO
