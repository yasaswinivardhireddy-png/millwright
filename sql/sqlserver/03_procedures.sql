-- Everything the agent, the application and the scheduled jobs may do.

-- Why an order needs a person, or NULL. The one definition of this rule: the view
-- uses it to explain, the rule trigger uses it to refuse.
CREATE FUNCTION maint.ApprovalNeed (@Cost decimal(12, 2), @SafetyCritical bit, @StopsMachine bit)
RETURNS TABLE WITH SCHEMABINDING AS RETURN
    SELECT NULLIF(CONCAT_WS('; ',
        CASE WHEN @Cost > CostLimit THEN CONCAT('it costs ', @Cost, ', more than ', CostLimit) END,
        CASE WHEN @SafetyCritical = 1 THEN 'the machine is safety-critical' END,
        CASE WHEN @StopsMachine = 1 THEN 'the machine has to stop' END), '') AS Reason
    -- Without a policy row the limit is 0, so everything that costs money needs a person.
    FROM (SELECT COALESCE(MAX(CostLimit), 0) AS CostLimit FROM maint.Policy) p;
GO

CREATE VIEW maint.OrderView AS
    SELECT o.WorkOrderId, a.Tag AS Asset, a.Area, o.Fault, o.Status, o.Cost, o.StopsMachine, a.SafetyCritical,
           t.Name AS Technician, o.DueOn, o.Notes, o.Comment, o.CreatedBy, o.CreatedAt, o.ApprovedBy, o.EscalatedAt,
           CASE WHEN o.Status = 'proposed' THEN n.Reason END AS NeedsPersonBecause,
           (SELECT STRING_AGG(CONCAT(op.Quantity, ' x ', p.Sku), ', ') WITHIN GROUP (ORDER BY p.Sku)
            FROM maint.WorkOrderPart op JOIN maint.Part p ON p.PartId = op.PartId
            WHERE op.WorkOrderId = o.WorkOrderId) AS Parts
    FROM maint.WorkOrder o
    JOIN maint.Asset a ON a.AssetId = o.AssetId
    LEFT JOIN maint.Technician t ON t.TechnicianId = o.TechnicianId
    CROSS APPLY maint.ApprovalNeed(o.Cost, a.SafetyCritical, o.StopsMachine) n;
GO

CREATE PROCEDURE maint.AssetInfo @Asset varchar(20) AS
BEGIN
    SET NOCOUNT ON;
    SELECT Tag AS asset, Kind AS kind, Area AS area, SafetyCritical AS safety_critical, LastServicedOn AS last_serviced_on
    FROM maint.Asset WHERE Tag = @Asset;
    IF @@ROWCOUNT = 0 THROW 50404, 'There is no such machine.', 1;
END;
GO

-- The machine's last orders, open ones first, and how long each fault stayed away.
CREATE PROCEDURE maint.AssetHistory @Asset varchar(20), @Last int = 6 AS
BEGIN
    SET NOCOUNT ON;
    SELECT TOP (@Last) o.WorkOrderId AS work_order_id, o.Fault AS fault, o.Status AS status,
           CONVERT(date, o.ClosedAt) AS closed_on,
           DATEDIFF(day, LAG(o.ClosedAt) OVER (PARTITION BY o.Fault ORDER BY o.ClosedAt), o.ClosedAt) AS days_since_same_fault,
           o.Notes AS notes
    FROM maint.WorkOrder o JOIN maint.Asset a ON a.AssetId = o.AssetId
    WHERE a.Tag = @Asset
    ORDER BY CASE WHEN o.ClosedAt IS NULL THEN 0 ELSE 1 END, o.ClosedAt DESC, o.WorkOrderId DESC;
END;
GO

CREATE PROCEDURE maint.FindParts @Asset varchar(20) AS
BEGIN
    SET NOCOUNT ON;
    SELECT p.Sku AS sku, p.Name AS name, p.Fixes AS fixes, p.UnitCost AS unit_cost, p.OnHand - p.Reserved AS available
    FROM maint.Part p JOIN maint.Asset a ON a.Kind = p.FitsKind
    WHERE a.Tag = @Asset
    ORDER BY p.Sku;
END;
GO

CREATE PROCEDURE maint.FindTechnicians @Asset varchar(20) AS
BEGIN
    SET NOCOUNT ON;
    SELECT t.TechnicianId AS technician_id, t.Name AS name, c.ValidUntil AS certified_until,
           (SELECT COUNT(*) FROM maint.WorkOrder o
            WHERE o.TechnicianId = t.TechnicianId AND o.Status IN ('proposed', 'approved', 'started')) AS open_orders
    FROM maint.Technician t
    CROSS JOIN (SELECT Kind FROM maint.Asset WHERE Tag = @Asset) a
    LEFT JOIN maint.Certificate c ON c.TechnicianId = t.TechnicianId AND c.Kind = a.Kind
    ORDER BY t.TechnicianId;
END;
GO

-- Opens an order and reserves its parts, or does neither. Asking again with the same
-- @RequestId returns the first order instead of opening a second one.
CREATE PROCEDURE maint.OpenWorkOrder
    @Asset        varchar(20),
    @Fault        varchar(20),
    @StopsMachine bit,
    @TechnicianId int,
    @Parts        nvarchar(max), -- [{"sku": "BRG-PU", "quantity": 2}]
    @DueOn        date,
    @Notes        nvarchar(1000),
    @RequestId    varchar(80) = NULL
AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    DECLARE @created TABLE (WorkOrderId int);
    DECLARE @lines TABLE (Sku varchar(30), PartId int, Quantity int);
    DECLARE @AssetId int = (SELECT AssetId FROM maint.Asset WHERE Tag = @Asset), @unknown nvarchar(200);

    INSERT @created SELECT WorkOrderId FROM maint.WorkOrder WHERE RequestId = @RequestId;
    IF @@ROWCOUNT > 0 GOTO answer;

    IF @AssetId IS NULL THROW 50404, 'There is no such machine.', 1;
    INSERT @lines (Sku, PartId, Quantity)
    SELECT j.sku, p.PartId, SUM(j.quantity)
    FROM OPENJSON(@Parts) WITH (sku varchar(30), quantity int) j LEFT JOIN maint.Part p ON p.Sku = j.sku
    GROUP BY j.sku, p.PartId;
    SELECT @unknown = CONCAT('There is no part ', MIN(Sku), '.') FROM @lines WHERE PartId IS NULL HAVING COUNT(*) > 0;
    IF @unknown IS NOT NULL THROW 50404, @unknown, 1;

    BEGIN TRY
        BEGIN TRANSACTION;
        INSERT maint.WorkOrder (AssetId, Fault, StopsMachine, TechnicianId, DueOn, Notes, RequestId)
        OUTPUT inserted.WorkOrderId INTO @created
        VALUES (@AssetId, @Fault, @StopsMachine, @TechnicianId, @DueOn, @Notes, @RequestId);

        INSERT maint.WorkOrderPart (WorkOrderId, PartId, Quantity)
        SELECT c.WorkOrderId, l.PartId, l.Quantity FROM @lines l CROSS JOIN @created c;
        COMMIT;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK;
        THROW;
    END CATCH;

answer:
    SELECT v.WorkOrderId AS work_order_id, v.Status AS status, v.Cost AS cost, v.Parts AS parts
    FROM maint.OrderView v JOIN @created c ON c.WorkOrderId = v.WorkOrderId;
END;
GO

CREATE PROCEDURE maint.SetStatus
    @WorkOrderId int,
    @Status      varchar(10),
    @ApprovedBy  nvarchar(60)  = NULL,
    @Comment     nvarchar(400) = NULL
AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    UPDATE maint.WorkOrder
    SET Status = @Status,
        ApprovedBy = COALESCE(@ApprovedBy, ApprovedBy),
        Comment = COALESCE(@Comment, Comment),
        ClosedAt = CASE WHEN @Status IN ('done', 'cancelled') THEN SYSUTCDATETIME() END
    WHERE WorkOrderId = @WorkOrderId;
    IF @@ROWCOUNT = 0 THROW 50404, 'There is no such order.', 1;

    IF @Status = 'done'
        UPDATE a SET LastServicedOn = CONVERT(date, SYSUTCDATETIME())
        FROM maint.Asset a JOIN maint.WorkOrder o ON o.AssetId = a.AssetId
        WHERE o.WorkOrderId = @WorkOrderId AND o.Fault = 'service';

    SELECT WorkOrderId AS work_order_id, Status AS status, Cost AS cost, ApprovedBy AS approved_by
    FROM maint.OrderView WHERE WorkOrderId = @WorkOrderId;
END;
GO

-- Which of these orders have been decided, by whom and with what comment. The person
-- comes from the audit trail, which nobody can edit.
CREATE PROCEDURE maint.Decisions @Orders nvarchar(max) /* [1001, 1002] */ AS
BEGIN
    SET NOCOUNT ON;
    SELECT o.WorkOrderId AS work_order_id, CAST(CASE WHEN o.Status = 'cancelled' THEN 0 ELSE 1 END AS bit) AS approved,
           COALESCE(p.Name, N'The system') AS person, o.Comment AS comment
    FROM OPENJSON(@Orders) WITH (WorkOrderId int '$') j
    JOIN maint.WorkOrder o ON o.WorkOrderId = j.WorkOrderId
    OUTER APPLY (
        SELECT TOP (1) a.Actor FROM maint.Audit a
        WHERE a.TableName = 'WorkOrder' AND a.RowId = o.WorkOrderId AND JSON_VALUE(a.Before, '$.Status') = 'proposed'
          AND JSON_VALUE(a.After, '$.Status') <> 'proposed'
        ORDER BY a.AuditId
    ) d
    LEFT JOIN maint.Person p ON p.Login = d.Actor
    WHERE o.Status <> 'proposed';
END;
GO

CREATE PROCEDURE maint.ReceiveParts @PurchaseRequestId int AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    DECLARE @received TABLE (PartId int, Quantity int);
    BEGIN TRANSACTION;
    UPDATE maint.PurchaseRequest SET ReceivedAt = SYSUTCDATETIME()
    OUTPUT inserted.PartId, inserted.Quantity INTO @received
    WHERE PurchaseRequestId = @PurchaseRequestId AND ReceivedAt IS NULL;
    IF @@ROWCOUNT = 0 THROW 50404, 'There is no such open request.', 1;
    UPDATE p SET OnHand = p.OnHand + r.Quantity FROM maint.Part p JOIN @received r ON r.PartId = p.PartId;
    COMMIT;
END;
GO
