"""
What every meter shares: who is never counted, and the bounds of a month (WP3 §3, §4).
"""

from __future__ import annotations

from datetime import date, datetime, time

import frappe
from frappe.utils import get_first_day, get_last_day, getdate

#: Meter keys, in report order (WP3 §4.1)
METER_KEYS = (
    "hr.employees",
    "payroll.processed_employees",
    "asset.count",
    "helpdesk.agents",
    "crm.users",
    "erp.users",
    "platform.companies",
    "helpdesk.tickets",
    "crm.leads",
    "platform.storage_gb",
    "email.outgoing",
)

#: Counted per company as well as in total (D34). The rest are site-wide only.
PER_COMPANY = frozenset({"hr.employees", "payroll.processed_employees", "asset.count"})

#: Billed on the peak at the same moment, worked out from seat events (§6)
SEAT_KEYS = ("helpdesk.agents", "crm.users")

#: Readings that count from the 1st of the month to the end of the day (§4.1)
MONTH_TO_DATE = frozenset(
    {"hr.employees", "payroll.processed_employees", "helpdesk.tickets", "crm.leads", "email.outgoing"}
)

#: Month figure is the last reading, not the highest (§4.1)
CURRENT = frozenset({"platform.companies", "platform.storage_gb"})


def excluded_users() -> set[str]:
    """Administrator, Guest and Ticktix staff (WP1 ``staff_user_ids``): never counted (§3).

    Not ``is_staff()``: that turns False when the staff list is old, which would make every
    staff user billable during a fetch outage. Cached for the request.
    """
    from frappe_ticktix.plugins.entitlements import cache

    cached = cache.get("meters:excluded")
    if cached is not cache.MISSING:
        return cached

    from frappe_ticktix.plugins.entitlements.checks import staff_user_ids

    try:
        staff = set(staff_user_ids())
    except Exception:
        staff = set()
    excluded = staff | {"Administrator", "Guest"}
    return cache.set("meters:excluded", excluded)


def month_bounds(day: date | str | None = None) -> tuple[datetime, datetime]:
    """First day 00:00:00 and last day 23:59:59.999999 of the month ``day`` is in."""
    day = getdate(day)
    return (
        datetime.combine(get_first_day(day), time.min),
        datetime.combine(get_last_day(day), time.max),
    )


def day_bounds(day: date | str) -> tuple[datetime, datetime]:
    day = getdate(day)
    return datetime.combine(day, time.min), datetime.combine(day, time.max)


def companies() -> list[str]:
    return frappe.get_all("Company", pluck="name", order_by="name asc")


def installed(app: str) -> bool:
    try:
        return app in frappe.get_installed_apps()
    except Exception:
        return False


def table_exists(doctype: str) -> bool:
    try:
        return bool(frappe.db.exists("DocType", doctype))
    except Exception:
        return False


def staff_employees() -> set[str]:
    """Employees linked to an excluded user (D20: staff never counted as employees)."""
    users = excluded_users() - {"Guest"}
    if not users:
        return set()
    return set(frappe.get_all("Employee", filters={"user_id": ("in", list(users))}, pluck="name"))
