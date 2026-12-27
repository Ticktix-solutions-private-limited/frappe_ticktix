"""
Employees: anyone who counted on any day in the month (WP3 §5, D2).

An Employee counts for a month and company when it was in that company and is not staff, and
either its status was Active or Suspended at some moment in the month, or it is Left with a
relieving date on or after the 1st. It never counts when relieved before the month began, or
when it joins after the month ends (pre-boarding, D60). Inactive never counts.

History comes from three sources, unioned, because none is complete on its own:

1. the ``members`` stored with each day's reading (catches ``db_set`` changes, such as an
   Employee Transfer with a new ID, which leave no Version);
2. the state at the end of the period: the current record, wound back through later Versions;
3. the ``Version`` log, for changes between two readings (Active at 10:00, Inactive at 17:00).
"""

from __future__ import annotations

import json
from datetime import date, datetime

import frappe
from frappe.utils import getdate, now_datetime

from frappe_ticktix.plugins.entitlements.meters import common

COUNTING = ("Active", "Suspended")
SNAPSHOT = "Ticktix Usage Snapshot"
KEY = "hr.employees"


def _company_filter(company: str | None) -> dict:
    return {"company": company} if company else {}


def members_on(day: date | str, company: str | None = None) -> set[str]:
    """Who satisfies the rule on ``day`` itself, from the current records."""
    day = getdate(day)
    month_start, month_end = common.month_bounds(day)
    rows = frappe.get_all(
        "Employee",
        filters={**_company_filter(company)},
        fields=["name", "status", "relieving_date", "date_of_joining"],
    )
    out = set()
    for row in rows:
        if not _in_month_window(row, month_start.date(), month_end.date()):
            continue
        if row.status in COUNTING:
            out.add(row.name)
        elif row.status == "Left" and row.relieving_date and getdate(row.relieving_date) >= day:
            out.add(row.name)
    return out - common.staff_employees()


def _in_month_window(row, ms: date, me: date) -> bool:
    if row.relieving_date and getdate(row.relieving_date) < ms:
        return False
    if row.date_of_joining and getdate(row.date_of_joining) > me:
        return False
    return True


def members_from_snapshots(company: str | None, start: date, end: date) -> set[str]:
    out: set[str] = set()
    for members in frappe.get_all(
        SNAPSHOT,
        filters={"meter_key": KEY, "company": company or "", "reading_date": ("between", [start, end])},
        pluck="members",
    ):
        if members:
            try:
                out.update(json.loads(members))
            except ValueError:
                continue
    return out


def members_at(company: str | None, moment: datetime) -> set[str]:
    """Who was Active or Suspended, in ``company``, at ``moment`` (source 2, §5.2).

    The current record, wound back through any Version written after ``moment``: the first
    later change of status or company holds the value it had then. For the month in progress
    there are none, so this is simply the current state.
    """
    rows = frappe.get_all("Employee", fields=["name", "status", "company"])
    state = {row.name: [row.status, row.company] for row in rows}
    later = frappe.get_all(
        "Version",
        filters={"ref_doctype": "Employee", "creation": (">", moment)},
        fields=["docname", "data"],
        order_by="creation asc",
    )
    wound: set[tuple[str, int]] = set()
    for row in later:
        if row.docname not in state:
            continue
        try:
            changed = json.loads(row.data or "{}").get("changed") or []
        except ValueError:
            continue
        for change in changed:
            index = {"status": 0, "company": 1}.get(change[0] if change else None)
            if index is None or (row.docname, index) in wound:
                continue
            state[row.docname][index] = change[1]
            wound.add((row.docname, index))
    return {
        name
        for name, (status, emp_company) in state.items()
        if status in COUNTING and (not company or emp_company == company)
    }


def members_now(company: str | None) -> set[str]:
    return members_at(company, now_datetime())


def members_from_versions(company: str | None, start: datetime, end: datetime) -> set[str]:
    """Employees whose status was Active or Suspended on one side of a change in the period."""
    out: set[str] = set()
    rows = frappe.get_all(
        "Version",
        filters={
            "ref_doctype": "Employee",
            "creation": ("between", [start, end]),
        },
        fields=["docname", "data"],
    )
    rows = [r for r in rows if '"status"' in (r.data or "") or '"company"' in (r.data or "")]
    if not rows:
        return out
    current = {
        row.name: row
        for row in frappe.get_all(
            "Employee",
            filters={"name": ("in", list({r.docname for r in rows}))},
            fields=["name", "company", "status"],
        )
    }
    for row in rows:
        try:
            changed = json.loads(row.data or "{}").get("changed") or []
        except ValueError:
            continue
        status_change = next((c for c in changed if c and c[0] == "status"), None)
        company_change = next((c for c in changed if c and c[0] == "company"), None)
        now = current.get(row.docname)
        if status_change:
            counted = bool({status_change[1], status_change[2]} & set(COUNTING))
        else:
            # A move between companies alone: counted in both while its status counts (D60)
            counted = bool(company_change and now and now.status in COUNTING)
        if not counted:
            continue
        if company:
            companies = {company_change[1], company_change[2]} if company_change else {now.company if now else None}
            if company not in companies:
                continue
        out.add(row.docname)
    return out


def left_in_month(company: str | None, start: datetime) -> set[str]:
    """Rule (b): Left with a relieving date on or after the 1st."""
    return set(
        frappe.get_all(
            "Employee",
            filters={"status": "Left", "relieving_date": (">=", start.date()), **_company_filter(company)},
            pluck="name",
        )
    )


def month_set(company: str | None, start: datetime, end: datetime, *, use_snapshots: bool = True) -> set[str]:
    """Everyone counted for the month from ``start`` up to ``end`` (§5.2)."""
    names: set[str] = set()
    if use_snapshots:
        names |= members_from_snapshots(company, start.date(), end.date())
    names |= members_at(company, min(end, now_datetime()))
    names |= members_from_versions(company, start, end)
    names |= left_in_month(company, start)
    if not names:
        return names

    month_start, month_end = common.month_bounds(start)
    rows = frappe.get_all(
        "Employee",
        filters={"name": ("in", list(names))},
        fields=["name", "relieving_date", "date_of_joining"],
    )
    known = {row.name: row for row in rows}
    kept = set()
    for name in names:
        row = known.get(name)
        # A record deleted since keeps counting from the stored daily membership.
        if row is None or _in_month_window(row, month_start.date(), month_end.date()):
            kept.add(name)
    return kept - common.staff_employees()


def month_to_date(company: str | None, day: date | str, *, use_snapshots: bool = True) -> int:
    """The daily reading for ``day``: distinct employees counted from the 1st to its end."""
    start, _ = common.month_bounds(day)
    _, end = common.day_bounds(day)
    return len(month_set(company, start, end, use_snapshots=use_snapshots))


def site_month_to_date(day: date | str, *, use_snapshots: bool = True) -> int:
    """The site total: the union of names, not the sum of the companies (D34)."""
    start, _ = common.month_bounds(day)
    _, end = common.day_bounds(day)
    return len(month_set(None, start, end, use_snapshots=use_snapshots))
