"""
The client's Company Admin (WP1 §8, D21, D23).

Administrator stays with Ticktix. The client's own administrator is a Company Admin: a
hidden flag on User plus every desk role given directly, except Administrator and the
billed seat roles (Agent, Agent Manager, CRM Agent). The client adds a seat role to an
admin by hand when the admin really does that work, and then it counts (D23).

**No Role Profile.** In Frappe v16 a user with a role profile gets exactly the profile's
roles on every save, so a seat role ticked by hand would be removed (WP1 §8).

Also the role sets for Ticktix staff levels (D21), used by :mod:`staff`.
"""

from __future__ import annotations

import frappe

#: the hidden Check on User. Read-only to the client: :func:`staff.guard_staff_fields`.
COMPANY_ADMIN_FIELD = "ticktix_company_admin"

#: roles Frappe gives automatically, which are never assigned by hand
AUTOMATIC = {"Administrator", "Guest", "All", "Desk User"}

#: never given to a Company Admin: Administrator, and the seat roles the client pays for.
#: Employee and Employee Self Service too: ERPNext removes them from any user who is not
#: linked to an Employee record, so they cannot be given here.
EXCLUDED = AUTOMATIC | {"Agent", "Agent Manager", "CRM Agent", "Employee", "Employee Self Service"}

#: the standard roles of each product, for a Support-level staff member (D21). Only the
#: roles that exist on the site are used.
PRODUCT_ROLES: dict[str, tuple[str, ...]] = {
    "hr": ("HR Manager", "HR User"),
    "asset": ("Asset Manager", "Stock Manager", "Stock User"),
    "helpdesk": ("Agent Manager", "Agent"),
    "crm": ("Sales Manager", "Sales User", "CRM Agent"),
    "erp": (
        "Accounts Manager",
        "Accounts User",
        "Sales Manager",
        "Sales User",
        "Purchase Manager",
        "Purchase User",
        "Stock Manager",
        "Stock User",
        "Projects Manager",
    ),
    "mfg": ("Manufacturing Manager", "Manufacturing User"),
}


def _desk_roles() -> list[str]:
    return frappe.get_all("Role", filters={"desk_access": 1, "disabled": 0}, pluck="name")


def company_admin_roles() -> list[str]:
    """Every desk role that is not disabled, minus Administrator and the seat roles."""
    return sorted(set(_desk_roles()) - EXCLUDED)


def all_desk_roles() -> list[str]:
    """Every desk role except Administrator: Implementation and Platform staff (D21)."""
    return sorted(set(_desk_roles()) - AUTOMATIC - {"Employee", "Employee Self Service"})


def product_roles(plan) -> list[str]:
    """The roles of the products this client has bought, that exist on the site."""
    wanted = {role for code in plan.products for role in PRODUCT_ROLES.get(code, ())}
    if not wanted:
        return []
    return sorted(frappe.get_all("Role", filters={"name": ("in", list(wanted)), "disabled": 0}, pluck="name"))


def make_company_admin(user: str) -> None:
    """Make ``user`` the client's Company Admin. Adds roles; never removes one."""
    frappe.db.set_value("User", user, COMPANY_ADMIN_FIELD, 1, update_modified=False)
    doc = frappe.get_doc("User", user)
    missing = [r for r in company_admin_roles() if r not in {d.role for d in doc.roles}]
    if missing:
        doc.flags.ignore_permissions = True
        doc.add_roles(*missing)


def sync_company_admins() -> int:
    """Give every Company Admin the roles an upgrade has added (after every migrate)."""
    if not frappe.get_meta("User").has_field(COMPANY_ADMIN_FIELD):
        return 0
    changed = 0
    for user in frappe.get_all("User", filters={COMPANY_ADMIN_FIELD: 1, "enabled": 1}, pluck="name"):
        before = set(frappe.get_roles(user))
        make_company_admin(user)
        if set(frappe.get_roles(user)) != before:
            changed += 1
    return changed


def is_company_admin(user: str | None = None) -> bool:
    """The flag is set and the user is not Ticktix staff (WP1 §8)."""
    from frappe_ticktix.plugins.entitlements import checks

    user = user or frappe.session.user
    if not user or user in ("Guest", "Administrator"):
        return False
    if user == frappe.session.user and checks.is_staff():
        return False
    if not frappe.get_meta("User").has_field(COMPANY_ADMIN_FIELD):
        return False
    return bool(frappe.db.get_value("User", user, COMPANY_ADMIN_FIELD))
