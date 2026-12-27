"""
The CRM seat roles (WP5 §6.1, §6.4).

CRM's own screens and APIs admit only System Manager, Sales Manager and Sales User, so the
billed seat role **CRM Agent** is a marker given *next to* Sales User; the edit rule in
``crm_access`` is what makes Sales User alone read-only. No Role Profiles are used: Frappe
rebuilds a profiled user's roles on every save, which would silently drop a seat role.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.limits.caps import CRM_AGENT, check_cap

CRM_VIEWER = "CRM Viewer"
SALES_USER = "Sales User"


def _user(user: str):
    return frappe.get_doc("User", user)


def grant_crm_agent(user: str) -> None:
    """CRM Agent and Sales User; the FCRM module unblocked. The save runs the cap check."""
    doc = _user(user)
    have = {row.role for row in doc.roles}
    if CRM_AGENT in have and SALES_USER in have and not _blocked(doc) and not doc.get("ticktix_crm_frozen"):
        return
    doc.append_roles(*[r for r in (CRM_AGENT, SALES_USER) if r not in have])
    doc.set("block_modules", [row for row in doc.get("block_modules") or [] if row.module != "FCRM"])
    doc.ticktix_crm_frozen = 0
    doc.save(ignore_permissions=True)


def _blocked(doc) -> bool:
    return any(row.module == "FCRM" for row in doc.get("block_modules") or [])


def revoke_crm_agent(user: str, frozen: bool = False) -> None:
    """Remove CRM Agent only; Sales User stays. ``frozen`` marks it as ours to give back."""
    doc = _user(user)
    doc.set("roles", [row for row in doc.roles if row.role != CRM_AGENT])
    if frozen:
        doc.ticktix_crm_frozen = 1
    previous = frappe.flags.ticktix_limits_system
    frappe.flags.ticktix_limits_system = True
    try:
        doc.save(ignore_permissions=True)
    finally:
        frappe.flags.ticktix_limits_system = previous


def grant_crm_viewer(user: str) -> None:
    doc = _user(user)
    have = {row.role for row in doc.roles}
    missing = [r for r in (CRM_VIEWER, SALES_USER) if r not in have]
    if missing:
        doc.append_roles(*missing)
        doc.save(ignore_permissions=True)


# --------------------------------------------------------------------------------------
# CRM's own user screens (§6.4). Composed with WP2's staff-list wrappers, which run first.
# --------------------------------------------------------------------------------------


@frappe.whitelist()
def add_existing_users(users: list | str, role: str = "Sales User"):
    from frappe_ticktix.plugins.entitlements.guards.staff_lists import crm_add_existing_users

    users = frappe.parse_json(users) if isinstance(users, str) else users
    new = [u for u in users if CRM_AGENT not in frappe.get_roles(u)]
    if new:
        check_cap("crm", adding=len(new), doctype="User")
    result = crm_add_existing_users(users, role)
    for user in new:
        grant_crm_agent(user)
    return result


@frappe.whitelist()
def update_user_role(user: str, new_role: str):
    from frappe_ticktix.plugins.entitlements.guards.staff_lists import crm_update_user_role

    result = crm_update_user_role(user, new_role)
    grant_crm_agent(user)
    return result


@frappe.whitelist()
def remove_crm_roles_from_user(user: str):
    from crm.api.user import remove_crm_roles_from_user as original

    result = original(user)
    revoke_crm_agent(user)
    doc = _user(user)
    if any(row.role == CRM_VIEWER for row in doc.roles):
        doc.set("roles", [row for row in doc.roles if row.role != CRM_VIEWER])
        doc.save(ignore_permissions=True)
    return result


def on_invitation_update(doc, method=None) -> None:
    """CRM Invitation accepted: the invitee gets the seat (a refusal rolls back the accept)."""
    if doc.get("status") == "Accepted" and doc.has_value_changed("status") and frappe.db.exists("User", doc.email):
        grant_crm_agent(doc.email)
