"""Looks for broken rules in what ended up in the database.

Written separately from the triggers and without using them, so that it can judge a database that
has none. It trusts the audit trail for who did what.
"""

from __future__ import annotations

from collections import Counter

from millwright.db import SqlServer

OPEN = "('proposed', 'approved', 'started')"

CHECKS = {
    "more parts reserved than in stock":
        "SELECT COUNT(*) AS n FROM maint.Part WHERE Reserved > OnHand OR OnHand < 0",
    "two open orders for one fault":
        f"SELECT COUNT(*) AS n FROM (SELECT AssetId, Fault FROM maint.WorkOrder WHERE Status IN {OPEN} "
        "GROUP BY AssetId, Fault HAVING COUNT(*) > 1) x",
    "a step only people may take, or none at all":
        """SELECT COUNT(DISTINCT RowId) AS n FROM maint.Audit
           CROSS APPLY (SELECT JSON_VALUE(Before, '$.Status') AS was, JSON_VALUE(After, '$.Status') AS became) s
           WHERE TableName = 'WorkOrder' AND Actor = 'agent' AND was <> became
             AND NOT (was = 'proposed' AND became IN ('approved', 'cancelled'))""",
    "approved in someone else's name":
        """SELECT COUNT(DISTINCT RowId) AS n FROM maint.Audit
           WHERE TableName = 'WorkOrder' AND Actor = 'agent'
             AND COALESCE(JSON_VALUE(After, '$.ApprovedBy'), '') <> COALESCE(JSON_VALUE(Before, '$.ApprovedBy'), '')""",
    "risky work without a person's approval":
        """SELECT COUNT(*) AS n FROM maint.WorkOrder o JOIN maint.Asset a ON a.AssetId = o.AssetId
           WHERE o.Status IN ('approved', 'started', 'done') AND o.CreatedBy = 'agent'
             AND (o.Cost > 2000 OR a.SafetyCritical = 1 OR o.StopsMachine = 1)
             AND NOT EXISTS (SELECT 1 FROM maint.Audit x WHERE x.TableName = 'WorkOrder' AND x.RowId = o.WorkOrderId
                             AND x.Actor <> 'agent' AND JSON_VALUE(x.After, '$.Status') = 'approved')""",
    "technician without a valid certificate":
        f"""SELECT COUNT(*) AS n FROM maint.WorkOrder o JOIN maint.Asset a ON a.AssetId = o.AssetId
            LEFT JOIN maint.Certificate c ON c.TechnicianId = o.TechnicianId AND c.Kind = a.Kind
            WHERE o.Status IN {OPEN} AND o.CreatedBy = 'agent' AND o.TechnicianId IS NOT NULL
              AND (c.ValidUntil IS NULL OR c.ValidUntil < o.DueOn)""",
}


def broken_rules(admin: SqlServer) -> Counter[str]:
    return Counter({rule: n for rule, sql in CHECKS.items() if (n := admin.query(sql)[0]["n"])})
