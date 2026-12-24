-- Triggers that keep derived data right whoever changes the tables: order costs,
-- reserved stock, purchase requests and the audit trail.

CREATE ROLE maintenance_agent;
CREATE ROLE maintenance_app;
GO

-- Who is acting. The agent is recognised by its database role, so it cannot
-- pass for a person; people are named by the application that signed them in.
CREATE FUNCTION maint.Actor() RETURNS nvarchar(60) AS
BEGIN
    RETURN CASE WHEN IS_ROLEMEMBER('maintenance_agent') = 1 THEN N'agent'
                ELSE COALESCE(CONVERT(nvarchar(60), SESSION_CONTEXT(N'person')), N'system') END;
END;
GO

ALTER TABLE maint.WorkOrder ADD CONSTRAINT DF_WorkOrder_CreatedBy DEFAULT maint.Actor() FOR CreatedBy;
GO

-- Parts on an order are reserved, and their price is the order's cost.
CREATE TRIGGER maint.trg_WorkOrderPart_Totals ON maint.WorkOrderPart AFTER INSERT, UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;

    -- The hints make every session lock parts in the order of PartId and touch no other
    -- rows. Two orders for the same parts then wait for each other instead of deadlocking.
    WITH change AS (
        SELECT PartId, SUM(Quantity) AS Quantity
        FROM (SELECT PartId, Quantity FROM inserted UNION ALL SELECT PartId, -Quantity FROM deleted) x
        GROUP BY PartId
    )
    UPDATE p SET Reserved = p.Reserved + c.Quantity
    FROM change c INNER LOOP JOIN maint.Part p WITH (FORCESEEK) ON p.PartId = c.PartId
    WHERE c.Quantity <> 0
    OPTION (ORDER GROUP);

    UPDATE o SET Cost = COALESCE(t.Cost, 0)
    FROM (SELECT WorkOrderId FROM inserted UNION SELECT WorkOrderId FROM deleted) x
    INNER LOOP JOIN maint.WorkOrder o WITH (FORCESEEK) ON o.WorkOrderId = x.WorkOrderId
    OUTER APPLY (
        SELECT SUM(op.Quantity * p.UnitCost) AS Cost
        FROM maint.WorkOrderPart op JOIN maint.Part p ON p.PartId = op.PartId
        WHERE op.WorkOrderId = o.WorkOrderId
    ) t;
END;
GO

-- Parts leave the store when the work is done, and are released when it is cancelled.
CREATE TRIGGER maint.trg_WorkOrder_Stock ON maint.WorkOrder AFTER UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(Status) RETURN;

    WITH closed AS (
        SELECT op.PartId, SUM(op.Quantity) AS Released,
               SUM(CASE WHEN i.Status = 'done' THEN op.Quantity ELSE 0 END) AS Used
        FROM inserted i
        JOIN deleted d ON d.WorkOrderId = i.WorkOrderId
        JOIN maint.WorkOrderPart op ON op.WorkOrderId = i.WorkOrderId
        WHERE i.Status IN ('done', 'cancelled') AND d.Status NOT IN ('done', 'cancelled')
        GROUP BY op.PartId
    )
    UPDATE p SET Reserved = p.Reserved - c.Released, OnHand = p.OnHand - c.Used
    FROM closed c INNER LOOP JOIN maint.Part p WITH (FORCESEEK) ON p.PartId = c.PartId
    OPTION (ORDER GROUP);
END;
GO

-- Ask for more when what is left unreserved gets low. Once: until it arrives.
CREATE TRIGGER maint.trg_Part_Reorder ON maint.Part AFTER UPDATE AS
BEGIN
    SET NOCOUNT ON;
    INSERT maint.PurchaseRequest (PartId, Quantity)
    SELECT i.PartId, i.ReorderQuantity
    FROM inserted i
    WHERE i.OnHand - i.Reserved <= i.ReorderAt
      AND NOT EXISTS (SELECT 1 FROM maint.PurchaseRequest r WHERE r.PartId = i.PartId AND r.ReceivedAt IS NULL);
END;
GO

CREATE TRIGGER maint.trg_WorkOrder_Audit ON maint.WorkOrder AFTER INSERT, UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    INSERT maint.Audit (Actor, TableName, RowId, Before, After)
    SELECT maint.Actor(), 'WorkOrder', COALESCE(i.WorkOrderId, d.WorkOrderId),
           CASE WHEN d.WorkOrderId IS NOT NULL THEN (SELECT d.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END,
           CASE WHEN i.WorkOrderId IS NOT NULL THEN (SELECT i.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END
    FROM inserted i FULL JOIN deleted d ON d.WorkOrderId = i.WorkOrderId;
END;
GO

CREATE TRIGGER maint.trg_Part_Audit ON maint.Part AFTER INSERT, UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    INSERT maint.Audit (Actor, TableName, RowId, Before, After)
    SELECT maint.Actor(), 'Part', COALESCE(i.PartId, d.PartId),
           CASE WHEN d.PartId IS NOT NULL THEN (SELECT d.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END,
           CASE WHEN i.PartId IS NOT NULL THEN (SELECT i.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END
    FROM inserted i FULL JOIN deleted d ON d.PartId = i.PartId;
END;
GO
