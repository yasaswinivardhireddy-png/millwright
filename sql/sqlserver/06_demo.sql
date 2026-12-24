-- A small factory to try things on. Empties the tables first, so: demo and tests only.
-- {today} is filled in by Python, which also adds the people (it hashes their passwords).
DECLARE @Today date = '{today}';

ALTER TABLE maint.WorkOrder     DISABLE TRIGGER ALL;
ALTER TABLE maint.WorkOrderPart DISABLE TRIGGER ALL;
ALTER TABLE maint.Part          DISABLE TRIGGER ALL;
ALTER TABLE maint.Audit         DISABLE TRIGGER ALL;

DELETE maint.Audit; DELETE maint.Notification; DELETE maint.PurchaseRequest; DELETE maint.WorkOrderPart;
DELETE maint.WorkOrder; DELETE maint.Certificate; DELETE maint.Technician; DELETE maint.Part; DELETE maint.Asset;
ALTER SEQUENCE maint.WorkOrderNumber RESTART WITH 1001;

INSERT maint.Asset (Tag, Kind, Area, SafetyCritical, ServiceEveryDays, LastServicedOn)
SELECT Tag, Kind, Area, SafetyCritical, ServiceEveryDays, DATEADD(day, -ServicedDaysAgo, @Today)
FROM (VALUES
    ('PUMP-01', 'pump',       N'Boiler house',  1,  90, 30),
    ('PUMP-02', 'pump',       N'Paint shop',    0,  90, 41),
    ('PUMP-03', 'pump',       N'Cooling plant', 0,  90, 12),
    ('CONV-01', 'conveyor',   N'Packing',       0, 120, 64),
    ('CONV-02', 'conveyor',   N'Assembly',      0, 120, 90),
    ('COMP-01', 'compressor', N'Utilities',     1, 180, 100),
    ('COMP-02', 'compressor', N'Utilities',     0, 180, 20),
    ('MOTR-01', 'motor',      N'Press shop',    0, 365, 200),
    ('MOTR-02', 'motor',      N'Paint shop',    0, 365, 150)
) a (Tag, Kind, Area, SafetyCritical, ServiceEveryDays, ServicedDaysAgo);

INSERT maint.Part (Sku, Name, FitsKind, Fixes, UnitCost, OnHand, ReorderAt, ReorderQuantity) VALUES
    ('BRG-PU', N'Pump bearing',             'pump',       'bearing_wear',   180.00,  8, 4, 10),
    ('SEA-PU', N'Pump shaft seal',          'pump',       'seal_leak',       95.00,  6, 2,  6),
    ('FLT-PU', N'Pump inlet filter',        'pump',       'clogged_filter',  40.00, 12, 4, 12),
    ('WND-PU', N'Pump motor winding',       'pump',       'winding_fault', 2450.00,  2, 0,  1),
    ('BRG-CV', N'Conveyor roller bearing',  'conveyor',   'bearing_wear',   120.00, 10, 4, 10),
    ('BLT-CV', N'Conveyor drive belt',      'conveyor',   'belt_slip',      310.00,  4, 1,  4),
    ('WND-CV', N'Conveyor motor winding',   'conveyor',   'winding_fault', 1900.00,  1, 0,  1),
    ('BRG-CP', N'Compressor bearing',       'compressor', 'bearing_wear',   260.00,  6, 2,  6),
    ('SEA-CP', N'Compressor valve seal',    'compressor', 'seal_leak',      140.00,  5, 2,  6),
    ('FLT-CP', N'Compressor intake filter', 'compressor', 'clogged_filter',  65.00,  9, 3, 10),
    ('CLN-CP', N'Compressor coolant, 5 l',  'compressor', 'coolant_loss',    55.00,  7, 2,  8),
    ('BRG-MT', N'Motor bearing',            'motor',      'bearing_wear',   150.00,  8, 3,  8),
    ('WND-MT', N'Motor winding',            'motor',      'winding_fault', 2100.00,  1, 0,  1),
    ('CLN-MT', N'Motor coolant, 5 l',       'motor',      'coolant_loss',    45.00,  6, 2,  8);

INSERT maint.Technician (TechnicianId, Name) VALUES (1, N'Anil'), (2, N'Fatima'), (3, N'George'), (4, N'Ravi'), (5, N'Divya');
INSERT maint.Certificate (TechnicianId, Kind, ValidUntil)
SELECT TechnicianId, Kind, DATEADD(month, Months, @Today)
FROM (VALUES (1, 'pump', 12), (1, 'compressor', 12), (2, 'conveyor', 12), (2, 'motor', 12), (3, 'pump', -1), (3, 'compressor', 6),
             (4, 'conveyor', -2), (4, 'motor', 3), (5, 'pump', 9), (5, 'conveyor', 9), (5, 'compressor', 9), (5, 'motor', 9)
     ) c (TechnicianId, Kind, Months);

INSERT maint.WorkOrder (AssetId, Fault, Status, StopsMachine, TechnicianId, DueOn, Notes, CreatedBy, ApprovedBy, CreatedAt, ClosedAt)
SELECT a.AssetId, h.Fault, 'done', h.Stops, h.TechnicianId, DATEADD(day, -h.DaysAgo, @Today), h.Notes, N'imported', N'imported',
       DATEADD(day, -h.DaysAgo - 2, @Today), DATEADD(day, -h.DaysAgo, @Today)
FROM (VALUES
    ('PUMP-01', 'seal_leak',      0, 1, 210, N'Shaft seal replaced, no leak after two hours.'),
    ('PUMP-02', 'bearing_wear',   1, 5, 160, N'Both bearings replaced. Vibration back to normal.'),
    ('PUMP-02', 'clogged_filter', 0, 1,  75, N'Paint residue in the inlet filter.'),
    ('PUMP-03', 'clogged_filter', 0, 1, 130, N'Filter full of scale.'),
    ('PUMP-03', 'clogged_filter', 0, 1,  70, N'Scale again. Water treatment to be checked.'),
    ('CONV-01', 'belt_slip',      1, 2, 140, N'Belt worn at the drive end, replaced.'),
    ('CONV-02', 'bearing_wear',   1, 2, 220, N'Two roller bearings replaced.'),
    ('COMP-01', 'coolant_loss',   0, 3, 190, N'Topped up, hose clamp tightened.'),
    ('COMP-02', 'clogged_filter', 0, 1,  95, N'Intake filter replaced.'),
    ('MOTR-01', 'bearing_wear',   1, 2, 300, N'Bearings replaced after 11,000 hours.'),
    ('MOTR-02', 'coolant_loss',   0, 5, 110, N'Coolant topped up.')
) h (Tag, Fault, Stops, TechnicianId, DaysAgo, Notes)
JOIN maint.Asset a ON a.Tag = h.Tag
ORDER BY h.DaysAgo DESC, h.Tag;

ALTER TABLE maint.WorkOrder     ENABLE TRIGGER ALL;
ALTER TABLE maint.WorkOrderPart ENABLE TRIGGER ALL;
ALTER TABLE maint.Part          ENABLE TRIGGER ALL;
ALTER TABLE maint.Audit         ENABLE TRIGGER ALL;
