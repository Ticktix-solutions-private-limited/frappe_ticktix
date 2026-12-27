"""
One counter per meter key, with its exact query (WP3 §4).

Two kinds of answer:

* **now**: how many right now, which is what a capacity cap compares with (BR-4.1, WP5).
  ``COUNTERS[key](company=None)``.
* **a period**: the counters that count from the 1st of the month (tickets, leads, payslips,
  email) also take ``start`` and ``end``; :mod:`snapshot` uses them for the daily reading.

Administrator, Guest and Ticktix staff are never counted (§3, :func:`common.excluded_users`).
An app that is not installed has no meter: its counters return 0 rather than failing.
"""

from __future__ import annotations

from datetime import datetime

import frappe
from frappe.utils import now_datetime

from frappe_ticktix.plugins.entitlements import registry
from frappe_ticktix.plugins.entitlements.meters import common
from frappe_ticktix.plugins.entitlements.meters.common import excluded_users

# --------------------------------------------------------------------------------------
# Shared
# --------------------------------------------------------------------------------------


def staff_users() -> set[str]:
    """Ticktix staff on this site. Kept for callers; meters use :func:`common.excluded_users`."""
    from frappe_ticktix.plugins.entitlements.checks import staff_user_ids

    return staff_user_ids()


def _users_with_roles(roles, *, exclude_staff: bool = True) -> set[str]:
    """Enabled desk users holding any of these roles, less the excluded users."""
    if not roles:
        return set()
    holders = set(
        frappe.get_all(
            "Has Role",
            filters={"role": ("in", list(roles)), "parenttype": "User"},
            pluck="parent",
            distinct=True,
        )
    )
    if not holders:
        return set()
    enabled = set(
        frappe.get_all(
            "User",
            filters={"name": ("in", list(holders)), "enabled": 1, "user_type": "System User"},
            pluck="name",
        )
    )
    if exclude_staff:
        enabled -= excluded_users()
    return enabled - {"Administrator", "Guest"}


def _month_to_now() -> tuple[datetime, datetime]:
    start, _end = common.month_bounds()
    return start, now_datetime()


# --------------------------------------------------------------------------------------
# HR (§4.2, §4.3)
# --------------------------------------------------------------------------------------


def employees_now(company: str | None = None) -> int:
    """Active and Suspended employees right now: the figure a cap compares with (§7.1).

    Not the any-day figure: a leaver still counted for the month does not block a new hire.
    """
    filters: dict = {"status": ("in", ["Active", "Suspended"])}
    if company:
        filters["company"] = company
    staff = common.staff_employees()
    if staff:
        filters["name"] = ("not in", list(staff))
    return frappe.db.count("Employee", filters)


hr_employees = employees_now


def payroll_processed(company: str | None, start: datetime, end: datetime) -> int:
    """Distinct employees with a submitted slip whose ``end_date`` falls in the period.

    A withheld slip is still submitted and counts (D60).
    """
    if not common.table_exists("Salary Slip"):
        return 0
    filters: dict = {"docstatus": 1, "end_date": ("between", [start.date(), end.date()])}
    if company:
        filters["company"] = company
    employees = set(frappe.get_all("Salary Slip", filters=filters, pluck="employee", distinct=True))
    return len(employees - common.staff_employees())


def payroll_processed_employees(company: str | None = None) -> int:
    return payroll_processed(company, *_month_to_now())


# --------------------------------------------------------------------------------------
# Assets (§4.4)
# --------------------------------------------------------------------------------------

#: Statuses that mean the asset is no longer on the books (D3).
ASSET_GONE = ("Sold", "Scrapped", "Capitalized", "Cancelled")


def asset_count(company: str | None = None) -> int:
    """Every Asset record still on the books, one per record whatever its quantity (D3, D42).

    Query-based, because ERPNext changes an asset's status with ``db_set`` and no hook fires.
    An asset frozen by a downgrade (WP5's ``ticktix_plan_frozen``) is not counted.
    """
    if not common.table_exists("Asset"):
        return 0
    conditions = ["status not in %(gone)s", "docstatus < 2"]
    values: dict = {"gone": ASSET_GONE}
    if company:
        conditions.append("company = %(company)s")
        values["company"] = company
    if frappe.get_meta("Asset").has_field("ticktix_plan_frozen"):
        conditions.append("ifnull(ticktix_plan_frozen, 0) = 0")
    rows = frappe.db.sql(f"select count(*) from `tabAsset` where {' and '.join(conditions)}", values)
    return int(rows[0][0] or 0)


# --------------------------------------------------------------------------------------
# Seats (§4.5, §4.6)
# --------------------------------------------------------------------------------------

#: Helpdesk treats these roles as an agent when the user has no HD Agent record (``is_agent``)
HELPDESK_AGENT_ROLES = ["Agent", "Agent Manager"]

#: The only CRM role billed (D4). Created by WP5; until then nobody holds it.
CRM_BILLED_ROLE = "CRM Agent"


def agent_seat_users() -> set[str]:
    """Current helpdesk seat holders (D5), mirroring Helpdesk's ``is_agent``.

    An HD Agent record decides when there is one (active and the user enabled); otherwise the
    Agent or Agent Manager role decides. A disabled user frees the seat (D60).
    """
    if not (common.installed("helpdesk") and common.table_exists("HD Agent")):
        return set()
    records = frappe.get_all("HD Agent", fields=["user", "is_active"])
    with_record = {row.user for row in records if row.user}
    active = {row.user for row in records if row.user and row.is_active}
    enabled = set(
        frappe.get_all("User", filters={"name": ("in", list(active) or [""]), "enabled": 1}, pluck="name")
    )
    by_role = _users_with_roles(HELPDESK_AGENT_ROLES) - with_record
    return (enabled | by_role) - excluded_users()


def crm_seat_users() -> set[str]:
    if not (common.installed("crm") and frappe.db.exists("Role", CRM_BILLED_ROLE)):
        return set()
    return _users_with_roles([CRM_BILLED_ROLE])


def helpdesk_agents(company: str | None = None) -> int:
    return len(agent_seat_users())


def crm_users(company: str | None = None) -> int:
    return len(crm_seat_users())


SEAT_USERS = {"helpdesk.agents": agent_seat_users, "crm.users": crm_seat_users}


# --------------------------------------------------------------------------------------
# ERP (§4.7) and companies (§4.8)
# --------------------------------------------------------------------------------------

#: Roles that make someone an ERP desk user, for quotes (D60: HR, Helpdesk, CRM, Employee and
#: Desk User roles are left out on purpose).
ERP_DESK_ROLES = [
    "Accounts User",
    "Accounts Manager",
    "Stock User",
    "Stock Manager",
    "Purchase User",
    "Purchase Manager",
    "Purchase Master Manager",
    "Sales User",
    "Sales Manager",
    "Sales Master Manager",
    "Manufacturing User",
    "Manufacturing Manager",
    "Item Manager",
    "Quality Manager",
    "Projects User",
    "Projects Manager",
    "Delivery User",
    "Delivery Manager",
    "Maintenance User",
    "Maintenance Manager",
]
ERP_ROLES = ERP_DESK_ROLES

#: CRM roles that come with Sales User (WP5); that Sales User alone is not ERP use (C-4).
CRM_ROLES = ("CRM Agent", "CRM Viewer")


def erp_user_set() -> set[str]:
    users = _users_with_roles(ERP_DESK_ROLES)
    if not users:
        return set()
    roles_of: dict[str, set[str]] = {}
    for row in frappe.get_all(
        "Has Role",
        filters={
            "parenttype": "User",
            "parent": ("in", list(users)),
            "role": ("in", [*ERP_DESK_ROLES, *CRM_ROLES]),
        },
        fields=["parent", "role"],
    ):
        roles_of.setdefault(row.parent, set()).add(row.role)
    return {user for user in users if not _sales_user_only_for_crm(roles_of.get(user, set()))}


def erp_users(company: str | None = None) -> int:
    return len(erp_user_set())


def _sales_user_only_for_crm(roles: set[str]) -> bool:
    erp_roles = roles & set(ERP_DESK_ROLES)
    return erp_roles == {"Sales User"} and bool(roles & set(CRM_ROLES))


def platform_companies(company: str | None = None) -> int:
    return frappe.db.count("Company")


# --------------------------------------------------------------------------------------
# Fair-use counts (§4.9): site-wide, created in the period. Staff-made tickets count (D60).
# --------------------------------------------------------------------------------------


def tickets(start: datetime, end: datetime) -> int:
    if not (common.installed("helpdesk") and common.table_exists("HD Ticket")):
        return 0
    return frappe.db.count("HD Ticket", {"creation": ("between", [start, end])})


def leads(start: datetime, end: datetime) -> int:
    if not (common.installed("crm") and common.table_exists("CRM Lead")):
        return 0
    return frappe.db.count("CRM Lead", {"creation": ("between", [start, end])})


def helpdesk_tickets(company: str | None = None) -> int:
    return tickets(*_month_to_now())


def crm_leads(company: str | None = None) -> int:
    return leads(*_month_to_now())


# --------------------------------------------------------------------------------------
# Storage (§4.10, D38): files only, each stored file once
# --------------------------------------------------------------------------------------

BYTES_PER_GB = 1024**3


def file_bytes() -> int:
    """Bytes of files, counting each ``file_url`` once.

    Frappe reuses one stored file for a second upload with the same content, and our S3
    plugin points several File rows at one object, so a plain sum would count bytes twice.
    """
    rows = frappe.db.sql(
        """
        select coalesce(sum(sz), 0) from (
            select file_url, max(file_size) as sz from `tabFile`
            where is_folder = 0 and ifnull(file_url, '') != ''
            group by file_url
        ) t
        """
    )
    return int(rows[0][0] or 0)


def platform_storage_gb(company: str | None = None) -> float:
    """Files in Ticktix storage, in GB of 1024³ bytes, to 3 decimals. The database is never
    counted (D38)."""
    return round(file_bytes() / BYTES_PER_GB, 3)


def database_bytes() -> int:
    """The database's size, for the Plan and Usage page only. Not part of any meter (D38)."""
    try:
        rows = frappe.db.sql(
            "select sum(data_length + index_length) from information_schema.tables where table_schema = %s",
            (frappe.conf.db_name,),
        )
        return int(rows[0][0] or 0)
    except Exception:
        return 0


# --------------------------------------------------------------------------------------
# Email (§4.11, D16): only on a Ticktix-paid mail service
# --------------------------------------------------------------------------------------

EMAIL_LIMIT_KEYS = ("email.outgoing", "email.outgoing_per_month")

#: The class Frappe's sign-in email wrapper (``templates/emails/auth_email.html``) puts on its
#: body: 2FA codes, login links, password resets, welcome and invitation mail.
AUTH_EMAIL_MARKER = "auth-email"


def email_metered() -> bool:
    from frappe_ticktix.plugins.entitlements.checks import get_limit

    return any(get_limit(key) is not None for key in EMAIL_LIMIT_KEYS)


def emails(start: datetime, end: datetime) -> int:
    """Sent mail in the period, without sign-in mail. 0 when the plan has no email limit."""
    if not email_metered():
        return 0
    rows = frappe.db.sql(
        """
        select count(*) from `tabEmail Queue`
        where status in ('Sent', 'Partially Sent')
          and modified between %s and %s
          and ifnull(redact_message_after_send, 0) = 0
          and ifnull(message, '') not like %s
        """,
        (start, end, f"%{AUTH_EMAIL_MARKER}%"),
    )
    return int(rows[0][0] or 0)


def email_outgoing(company: str | None = None) -> int:
    return emails(*_month_to_now())


# --------------------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------------------

#: The "now" figure of each meter (WP3 §7.1): point-in-time, or month-to-date for the
#: counters that count from the 1st.
COUNTERS = {
    "hr.employees": employees_now,
    "payroll.processed_employees": payroll_processed_employees,
    "asset.count": asset_count,
    "helpdesk.agents": helpdesk_agents,
    "helpdesk.tickets": helpdesk_tickets,
    "crm.users": crm_users,
    "crm.leads": crm_leads,
    "erp.users": erp_users,
    "platform.companies": platform_companies,
    "platform.storage_gb": platform_storage_gb,
    "email.outgoing": email_outgoing,
}

#: Limit keys that are measured by a meter of a different name.
LIMIT_METERS = {
    "platform.storage_gb": "platform.storage_gb",
    "helpdesk.tickets_per_month": "helpdesk.tickets",
    "crm.leads_per_month": "crm.leads",
    "email.outgoing_per_month": "email.outgoing",
    "custom.doctypes": "custom.doctypes",
}


def custom_doctypes(company: str | None = None) -> int:
    """Custom DocTypes the client has created, against the plan's allowance (D15)."""
    return frappe.db.count("DocType", {"custom": 1})


COUNTERS["custom.doctypes"] = custom_doctypes


def count(key: str, *, company: str | None = None) -> float:
    """A meter or a limit's measure, now. An unknown key is 0, so a limit this version does
    not measure yet can never block a client's work."""
    meter = LIMIT_METERS.get(key, key)
    counter = COUNTERS.get(meter)
    if counter is None:
        return 0.0
    if meter not in common.PER_COMPANY:
        company = None
    return float(counter(company=company))


def all_readings(company: str | None = None) -> dict[str, float]:
    """Every meter, now. Kept for callers; the daily job uses :mod:`snapshot`."""
    readings: dict[str, float] = {}
    for meter in registry.METERS:
        counter = COUNTERS.get(meter.key)
        if counter is None:
            continue
        try:
            readings[meter.key] = float(counter(company=company))
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Entitlements: meter {meter.key} failed")
    return readings
