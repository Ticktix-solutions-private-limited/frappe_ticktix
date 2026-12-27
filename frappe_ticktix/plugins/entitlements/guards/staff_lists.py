"""
Ticktix staff left out of the Helpdesk and CRM user lists (WP2 §9, answers WP1 §7.8 Check).

Both apps read users with ``frappe.db.get_all`` / ``frappe.qb.get_query``, which ignore
permissions, so WP1's ``User`` query condition does not reach them. Their methods are
overridden here: the original runs, then staff rows are dropped. Staff themselves see
everyone. Staff are never counted either way (WP3); this only hides them.
"""

from __future__ import annotations

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import checks


def staff_user_names() -> set[str]:
    """Every local user that is a Ticktix staff member, by the staff field or the list."""
    from frappe_ticktix.plugins.entitlements.staff import STAFF_FIELD

    names = set(checks.staff_user_ids())
    if frappe.get_meta("User").has_field(STAFF_FIELD):
        names |= set(frappe.get_all("User", filters={STAFF_FIELD: ("is", "set")}, pluck="name"))
    return names


def _hide(rows):
    if checks.is_staff() or not rows:
        return rows
    staff = staff_user_names()
    if not staff:
        return rows
    return [row for row in rows if (row.get("name") if isinstance(row, dict) else row) not in staff]


@frappe.whitelist()
def helpdesk_get_users():
    from helpdesk.api.session import get_users

    return _hide(get_users())


@frappe.whitelist()
def crm_get_users(include_all: bool = False):
    from crm.api.session import get_users

    users, crm_users = get_users(include_all=include_all)
    return _hide(users), _hide(crm_users)


def _refuse_staff_targets(users) -> None:
    if checks.is_staff():
        return
    if isinstance(users, str):
        users = frappe.parse_json(users) if users.strip().startswith("[") else [users]
    if set(users or []) & staff_user_names():
        frappe.throw(_("User not found."), frappe.DoesNotExistError)


@frappe.whitelist()
def crm_add_existing_users(users, role: str = "Sales User"):
    from crm.api.user import add_existing_users

    _refuse_staff_targets(users)
    return add_existing_users(users, role)


@frappe.whitelist()
def crm_update_user_role(user: str, new_role: str):
    from crm.api.user import update_user_role

    _refuse_staff_targets([user])
    return update_user_role(user, new_role)


def hd_agent_query_conditions(user: str | None = None) -> str:
    """The Helpdesk agent list and pickers leave staff out (``permission_query_conditions``)."""
    from frappe_ticktix.plugins.entitlements.staff import STAFF_FIELD

    if checks.is_control_plane() or checks.is_staff():
        return ""
    if not frappe.get_meta("User").has_field(STAFF_FIELD):
        return ""
    return (
        "`tabHD Agent`.`user` not in (select `name` from `tabUser` "
        f"where ifnull(`{STAFF_FIELD}`, '') != '')"
    )
