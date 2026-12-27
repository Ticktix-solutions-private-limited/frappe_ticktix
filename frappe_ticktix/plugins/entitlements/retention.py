"""
Keeping data for as long as the plan says, and no longer.

Data retention is set per plan (BR-13.4). Today that means one thing in practice: raw
location points are kept for ninety days and then deleted, while the daily travel summaries
built from them are kept for the whole subscription (D6).

That split is deliberate. The raw points are the expensive part — they are what makes the
database grow, and the database counts towards the client's storage ceiling (D16) — while the
summaries are the part anyone ever looks at.

**Nothing here deletes anything the client has entered.** Location points are collected
automatically by the app, so a retention limit on them is housekeeping. Records a client
created are never deleted by a plan rule, even on a downgrade: they go read-only instead
(BRL-8).
"""

from __future__ import annotations

import frappe
from frappe.utils import add_days, nowdate

from frappe_ticktix.plugins.entitlements import checks

#: The default when the plan does not say, which is the published ninety days (D6).
DEFAULT_RAW_RETENTION_DAYS = 90

#: Deleted in batches, so a site with months of backlog does not hold a transaction open for
#: minutes or spike the database.
BATCH = 10000


def purge_location_history() -> dict[str, int]:
    """Delete raw location points older than the plan's retention period.

    Runs daily. Safe to run on a site that has never tracked anything, and on one where the
    plan has gone stale, because in that case the cached plan's retention still applies
    rather than nothing applying.
    """
    # plan_value, not get_limit: a retention period is a value the plan sets, not a ceiling
    # someone can exceed. get_limit answers None once a behaviour is "unlimited", so reading
    # it that way would ignore a plan that asked for 120 days and silently purge at 90.
    stated = checks.plan_value("hr.geo_raw_retention_days")
    days = int(stated) if stated not in (None, "") else DEFAULT_RAW_RETENTION_DAYS

    if days <= 0:
        # A plan that genuinely wants points kept for ever, which an enterprise contract may
        # ask for. Nothing is deleted, and the storage ceiling is what holds it in check.
        return {"deleted": 0, "retention_days": days}

    cutoff = add_days(nowdate(), -days)
    deleted = 0

    try:
        while True:
            rows = frappe.db.sql(
                """
                select name from `tabLive GEO Tracking`
                where device_date_time < %s
                limit %s
                """,
                (cutoff, BATCH),
                as_dict=True,
            )
            if not rows:
                break

            # Deleted straight from the table. These are machine-collected points with no
            # links, attachments or comments hanging off them, so the document-delete
            # machinery would cost a great deal and achieve nothing.
            frappe.db.sql(
                """
                delete from `tabLive GEO Tracking`
                where name in %(names)s
                """,
                {"names": tuple(row.name for row in rows)},
            )
            deleted += len(rows)
            frappe.db.commit()

            if len(rows) < BATCH:
                break
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: location history purge failed")

    if deleted:
        frappe.logger("entitlements").info(
            f"Deleted {deleted} raw location points older than {days} days"
        )

    return {"deleted": deleted, "retention_days": days}
