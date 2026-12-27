"""
The daily reading, and the month's figures (WP3 §4.1, §8).

One rule for our ERP: for every meter except the "current" ones (companies, storage) the
month's figure is the highest daily reading in the month; for "current" ones, the last. Each
reading is defined to make that true:

* employees, payslips, tickets, leads, email: counted **from the 1st to the end of that day**;
* assets: the highest count seen that day (the snapshot, or the intra-day peak kept in Redis);
* agents and CRM users: the peak at the same moment during that day, from seat events;
* ERP users, companies, storage: the count when the snapshot runs.

The job runs at 00:20 for the day before. It writes per company and for the site (``""``),
one row per day, key and company: a re-run overwrites and marks the row for re-sending.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import frappe
from frappe.utils import add_days, add_months, get_first_day, get_last_day, getdate, now, nowdate

from frappe_ticktix.plugins.entitlements import registry
from frappe_ticktix.plugins.entitlements.meters import common, counters, employees, seats

SNAPSHOT = "Ticktix Usage Snapshot"
BACKFILL_DAYS = 35
EMAIL_QUEUE_DAYS = 30


# --------------------------------------------------------------------------------------
# One reading
# --------------------------------------------------------------------------------------


def reading(key: str, company: str | None, day: date | str, *, source: str = "Daily") -> tuple[float, list | None]:
    """The §4.1 reading of ``key`` for ``day``, and the members for ``hr.employees``."""
    day = getdate(day)
    ms, _ = common.month_bounds(day)
    _, de = common.day_bounds(day)

    if key == "hr.employees":
        value = employees.month_to_date(company, day)
        members = sorted(employees.members_on(day, company)) if source == "Daily" else None
        return float(value), members
    if key == "payroll.processed_employees":
        return float(counters.payroll_processed(company, ms, de)), None
    if key == "asset.count":
        from frappe_ticktix.plugins.entitlements.meters import thresholds

        now_count = counters.asset_count(company)
        return float(max(now_count, thresholds.asset_peak(day, company))), None
    if key in common.SEAT_KEYS:
        return float(seats.peak(key, *common.day_bounds(day))[0]), None
    if key == "helpdesk.tickets":
        return float(counters.tickets(ms, de)), None
    if key == "crm.leads":
        return float(counters.leads(ms, de)), None
    if key == "email.outgoing":
        return float(counters.emails(ms, de)), None
    return float(counters.COUNTERS[key](company=None)), None


def _keys_for_day(day: date, source: str) -> list[str]:
    keys = list(common.METER_KEYS)
    # Not on a Ticktix-paid mail service: no email reading at all (§4.11). Email Queue is
    # cleared after 30 days, so an older day cannot be recounted and keeps what it had.
    if not counters.email_metered() or (
        source == "Backfill" and (getdate(nowdate()) - day).days > EMAIL_QUEUE_DAYS
    ):
        keys.remove("email.outgoing")
    return keys


def write_day(day: date | str, source: str = "Daily") -> int:
    """Write every reading for ``day``. One failing meter never stops the rest (§8.1)."""
    day = getdate(day)
    written = 0
    companies = common.companies()
    for key in _keys_for_day(day, source):
        try:
            targets = ([*companies, ""] if key in common.PER_COMPANY else [""])
            for company in targets:
                value, members = reading(key, company or None, day, source=source)
                upsert(day, key, company, value, source=source, members=members)
                written += 1
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.log_error(frappe.get_traceback(), f"Entitlements: meter {key} failed")
    return written


def upsert(day, key: str, company: str, value: float, *, source: str = "Daily", members=None) -> None:
    """One row per (date, key, company): a re-run overwrites and clears ``reported_at``."""
    meter = registry.METERS_BY_KEY.get(key)
    stamp = now()
    frappe.db.sql(
        """
        insert into `tabTicktix Usage Snapshot`
            (name, creation, modified, modified_by, owner, docstatus, idx,
             reading_date, meter_key, company, value, basis, source, members, reported_at)
        values (%(name)s, %(stamp)s, %(stamp)s, 'Administrator', 'Administrator', 0, 0,
             %(day)s, %(key)s, %(company)s, %(value)s, %(basis)s, %(source)s, %(members)s, null)
        on duplicate key update
            value = values(value), members = coalesce(values(members), members),
            source = values(source),
            reported_at = null, modified = values(modified)
        """,
        {
            "name": frappe.generate_hash(length=12),
            "stamp": stamp,
            "day": getdate(day),
            "key": key,
            "company": company or "",
            "value": value,
            "basis": meter.basis if meter else None,
            "source": source,
            "members": json.dumps(members) if members is not None else None,
        },
    )


# --------------------------------------------------------------------------------------
# Jobs (§8)
# --------------------------------------------------------------------------------------


def _on_control_plane() -> bool:
    from frappe_ticktix.plugins.entitlements.checks import is_control_plane

    return is_control_plane()


def daily_snapshot_job() -> int:
    """00:20: backfill any missed days, write yesterday, evaluate thresholds (§8.1).

    Meters even before a plan arrives, so the first report has history; reports go only once
    the site is provisioned (Check §8.1). Runs in every lifecycle state (D28).
    """
    if _on_control_plane():
        return 0
    yesterday = getdate(add_days(nowdate(), -1))
    written = backfill(yesterday)
    written += write_day(yesterday, "Daily")
    try:
        from frappe_ticktix.plugins.entitlements.meters import thresholds

        thresholds.evaluate()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: threshold evaluation failed")
    return written


#: Kept for the scheduler entry and callers of the first version
def take_daily_snapshot(on_date: str | None = None) -> int:
    if on_date:
        return write_day(on_date, "Daily")
    return daily_snapshot_job()


def backfill(yesterday: date) -> int:
    """Fill each day missed since the last reading, at most 35 days back (§8.3)."""
    last = frappe.db.sql(
        "select max(reading_date) from `tabTicktix Usage Snapshot` where source in ('Daily', 'Backfill')"
    )[0][0]
    if not last:
        return 0
    day = max(getdate(add_days(last, 1)), getdate(add_days(yesterday, -BACKFILL_DAYS)))
    written = 0
    while day < yesterday:
        written += write_day(day, "Backfill")
        day = getdate(add_days(day, 1))
    return written


def month_start_job() -> int:
    """00:05 on the 1st: seat baselines, so a month's peak needs only its own events (§6.4)."""
    if _on_control_plane():
        return 0
    return seats.month_start_baseline()


# --------------------------------------------------------------------------------------
# The month's figure
# --------------------------------------------------------------------------------------


def month_value(key: str, company: str | None = None, month: date | str | None = None) -> float:
    """The month's figure by the §4.1 basis, computed live, for the plan page and recounts."""
    ms, me = common.month_bounds(month or nowdate())
    current_month = ms.date() == get_first_day(getdate(nowdate()))
    end = min(me, frappe.utils.now_datetime()) if current_month else me
    if key not in common.PER_COMPANY:
        company = None

    if key == "hr.employees":
        return float(len(employees.month_set(company, ms, end)))
    if key == "payroll.processed_employees":
        return float(counters.payroll_processed(company, ms, me))
    if key in common.SEAT_KEYS:
        return float(seats.peak(key, ms, end)[0])
    if key == "helpdesk.tickets":
        return float(counters.tickets(ms, end))
    if key == "crm.leads":
        return float(counters.leads(ms, end))
    if key == "email.outgoing":
        return float(counters.emails(ms, end))

    stored = monthly_value(key, str(ms.date()), company=company)
    if not current_month:
        return stored
    now_value = counters.count(key, company=company)
    if key in common.CURRENT:
        return float(now_value)
    return float(max(stored, now_value))


def monthly_value(key: str, month_start: str, *, company: str | None = None) -> float:
    """The month's figure from the stored readings: the highest, or the last for "current"."""
    month_end = str(get_last_day(getdate(month_start)))
    rows = frappe.get_all(
        SNAPSHOT,
        filters={
            "meter_key": key,
            "company": company or "",
            "reading_date": ("between", [month_start, month_end]),
        },
        fields=["value"],
        order_by="reading_date desc" if key in common.CURRENT else "value desc",
        limit=1,
    )
    return float((rows[0].value if rows else 0) or 0)


def monthly_history(months: int = 12) -> list[dict[str, Any]]:
    """The last months' figures, from the stored readings, for the client's own page (BR-9.2)."""
    today = getdate(nowdate())
    history = []
    for offset in range(months):
        month_start = str(get_first_day(add_months(today, -offset)))
        meters = []
        for meter in registry.METERS:
            value = monthly_value(meter.key, month_start)
            if value:
                meters.append({"meter": meter.key, "label": meter.label, "basis": meter.basis, "value": value})
        if meters:
            history.append({"month": month_start, "meters": meters})
    return history


def purge_old_readings() -> int:
    """Replaced by the doctype's ``clear_old_logs`` (25 months, §2.1). Kept as a no-op for
    a scheduler entry left from an older version."""
    return 0
