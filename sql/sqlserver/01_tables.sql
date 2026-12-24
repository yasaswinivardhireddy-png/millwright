-- The maintenance system of record: machines, parts, technicians, work orders.
CREATE SCHEMA maint;
GO

CREATE TABLE maint.Policy (
    OnlyRow   bit            NOT NULL CONSTRAINT DF_Policy DEFAULT 1 CONSTRAINT PK_Policy PRIMARY KEY,
    CostLimit decimal(12, 2) NOT NULL, -- above this, a person has to approve
    CONSTRAINT CK_Policy_OnlyRow CHECK (OnlyRow = 1)
);

INSERT maint.Policy (CostLimit) VALUES (2000);

CREATE TABLE maint.Person (
    Login         nvarchar(60)   NOT NULL CONSTRAINT PK_Person PRIMARY KEY,
    Name          nvarchar(80)   NOT NULL,
    PasswordHash  varchar(200)   NOT NULL,
    ApprovalLimit decimal(12, 2) NOT NULL -- 0: may not approve anything
);

CREATE TABLE maint.Asset (
    AssetId          int IDENTITY NOT NULL CONSTRAINT PK_Asset PRIMARY KEY,
    Tag              varchar(20)  NOT NULL CONSTRAINT UQ_Asset_Tag UNIQUE,
    Kind             varchar(20)  NOT NULL,
    Area             nvarchar(40) NOT NULL,
    SafetyCritical   bit          NOT NULL,
    ServiceEveryDays int          NOT NULL CONSTRAINT CK_Asset_Service CHECK (ServiceEveryDays > 0),
    LastServicedOn   date         NOT NULL
);

CREATE TABLE maint.Part (
    PartId          int IDENTITY   NOT NULL CONSTRAINT PK_Part PRIMARY KEY,
    Sku             varchar(30)    NOT NULL CONSTRAINT UQ_Part_Sku UNIQUE,
    Name            nvarchar(80)   NOT NULL,
    FitsKind        varchar(20)    NOT NULL,
    Fixes           varchar(20)    NOT NULL,
    UnitCost        decimal(10, 2) NOT NULL CONSTRAINT CK_Part_Cost CHECK (UnitCost > 0),
    OnHand          int            NOT NULL,
    Reserved        int            NOT NULL CONSTRAINT DF_Part_Reserved DEFAULT 0,
    ReorderAt       int            NOT NULL,
    ReorderQuantity int            NOT NULL CONSTRAINT CK_Part_Reorder CHECK (ReorderQuantity > 0)
);

CREATE TABLE maint.PurchaseRequest (
    PurchaseRequestId int IDENTITY NOT NULL CONSTRAINT PK_PurchaseRequest PRIMARY KEY,
    PartId            int          NOT NULL CONSTRAINT FK_PurchaseRequest_Part REFERENCES maint.Part,
    Quantity          int          NOT NULL,
    RequestedAt       datetime2(3) NOT NULL CONSTRAINT DF_PurchaseRequest DEFAULT SYSUTCDATETIME(),
    ReceivedAt        datetime2(3) NULL
);
CREATE UNIQUE INDEX UX_PurchaseRequest_Open ON maint.PurchaseRequest (PartId) WHERE ReceivedAt IS NULL;

CREATE TABLE maint.Technician (
    TechnicianId int          NOT NULL CONSTRAINT PK_Technician PRIMARY KEY,
    Name         nvarchar(80) NOT NULL
);

CREATE TABLE maint.Certificate (
    TechnicianId int         NOT NULL CONSTRAINT FK_Certificate_Technician REFERENCES maint.Technician,
    Kind         varchar(20) NOT NULL,
    ValidUntil   date        NOT NULL,
    CONSTRAINT PK_Certificate PRIMARY KEY (TechnicianId, Kind)
);

CREATE SEQUENCE maint.WorkOrderNumber AS int START WITH 1001;

CREATE TABLE maint.WorkOrder (
    WorkOrderId  int            NOT NULL CONSTRAINT DF_WorkOrder_Id DEFAULT NEXT VALUE FOR maint.WorkOrderNumber
                                         CONSTRAINT PK_WorkOrder PRIMARY KEY,
    AssetId      int            NOT NULL CONSTRAINT FK_WorkOrder_Asset REFERENCES maint.Asset,
    Fault        varchar(20)    NOT NULL,
    Status       varchar(10)    NOT NULL CONSTRAINT DF_WorkOrder_Status DEFAULT 'proposed'
                                         CONSTRAINT CK_WorkOrder_Status
                                         CHECK (Status IN ('proposed', 'approved', 'started', 'done', 'cancelled')),
    StopsMachine bit            NOT NULL,
    TechnicianId int            NULL CONSTRAINT FK_WorkOrder_Technician REFERENCES maint.Technician,
    Cost         decimal(12, 2) NOT NULL CONSTRAINT DF_WorkOrder_Cost DEFAULT 0, -- kept by a trigger, never typed in
    DueOn        date           NOT NULL,
    Notes        nvarchar(1000) NOT NULL,
    Comment      nvarchar(400)  NULL,
    CreatedBy    nvarchar(60)   NOT NULL,
    CreatedAt    datetime2(3)   NOT NULL CONSTRAINT DF_WorkOrder_CreatedAt DEFAULT SYSUTCDATETIME(),
    ApprovedBy   nvarchar(60)   NULL,
    EscalatedAt  datetime2(3)   NULL,
    ClosedAt     datetime2(3)   NULL,
    RequestId    varchar(80)    NULL -- the caller's own id for the request, so that it can safely ask again
);
CREATE UNIQUE INDEX UX_WorkOrder_Request ON maint.WorkOrder (RequestId) WHERE RequestId IS NOT NULL;
CREATE INDEX IX_WorkOrder_Asset ON maint.WorkOrder (AssetId, ClosedAt DESC) INCLUDE (Fault, Status);

CREATE TABLE maint.WorkOrderPart (
    WorkOrderId int NOT NULL CONSTRAINT FK_WorkOrderPart_Order REFERENCES maint.WorkOrder,
    PartId      int NOT NULL CONSTRAINT FK_WorkOrderPart_Part REFERENCES maint.Part,
    Quantity    int NOT NULL CONSTRAINT CK_WorkOrderPart_Quantity CHECK (Quantity > 0),
    CONSTRAINT PK_WorkOrderPart PRIMARY KEY (WorkOrderId, PartId)
);

-- Which status may follow which, and which of these steps the agent may take.
CREATE TABLE maint.AllowedStep (
    FromStatus varchar(10) NOT NULL,
    ToStatus   varchar(10) NOT NULL,
    AgentMay   bit         NOT NULL,
    CONSTRAINT PK_AllowedStep PRIMARY KEY (FromStatus, ToStatus)
);

CREATE TABLE maint.Notification (
    NotificationId int IDENTITY   NOT NULL CONSTRAINT PK_Notification PRIMARY KEY,
    At             datetime2(3)   NOT NULL CONSTRAINT DF_Notification DEFAULT SYSUTCDATETIME(),
    Message        nvarchar(400)  NOT NULL
);

CREATE TABLE maint.Audit (
    AuditId   bigint IDENTITY NOT NULL CONSTRAINT PK_Audit PRIMARY KEY,
    At        datetime2(3)    NOT NULL CONSTRAINT DF_Audit DEFAULT SYSUTCDATETIME(),
    Actor     nvarchar(60)    NOT NULL,
    TableName varchar(20)     NOT NULL,
    RowId     int             NOT NULL,
    Before    nvarchar(max)   NULL,
    After     nvarchar(max)   NULL
);
CREATE INDEX IX_Audit_Row ON maint.Audit (TableName, RowId);
