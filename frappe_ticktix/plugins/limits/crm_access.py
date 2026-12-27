"""
Who can open the CRM, and who can change it (WP5 §6.2, §6.3, D4).

A billed **CRM Agent** creates and edits; a free **CRM Viewer** reads and reports; a System
Manager without CRM Agent sees the CRM read-only; a Sales User or Sales Manager alone (an ERP
clerk raising sales orders) does not open the CRM at all.

CRM's own ``check_app_permission`` is not whitelisted and cannot be overridden, so the page
is guarded through ``update_website_context`` and the apps screen through WP2's ``get_apps``.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import audit, checks, messages

CRM_AGENT = "CRM Agent"
CRM_VIEWER = "CRM Viewer"
#: CRM doctypes whose create, write and delete need the CRM Agent seat (§6.3 Check: notes and
#: call logs are part of crm.core, so they follow the same rule).
CRM_EDIT_DOCTYPES = ("CRM Lead", "CRM Deal", "CRM Organization", "CRM Task", "FCRM Note", "CRM Call Log")
READS = ("read", "select", "report", "export", "print", "email", "share")


def can_open_crm(user: str | None = None) -> bool:
    user = user or frappe.session.user
    if user == "Administrator" or checks.is_staff(user):
        return True
    if user == "Guest":
        return False
    try:
        from frappe.utils.modules import get_modules_from_all_apps_for_user

        modules = {m.get("module_name") for m in get_modules_from_all_apps_for_user(user)}
        if "FCRM" not in modules:
            return False
    except Exception:
        pass
    return bool(set(frappe.get_roles(user)) & {CRM_AGENT, CRM_VIEWER, "System Manager"})


def has_crm_permission(doc, ptype=None, user=None, debug=False) -> bool:
    """Reads are left to the standard rules; create, write and delete need CRM Agent (D4).

    Frappe v16 reads any falsy answer from a ``has_permission`` hook, None included, as a
    refusal (``has_controller_permissions``), so "no objection" is True here, not None.
    """
    if ptype in READS or ptype is None:
        return True
    user = user or frappe.session.user
    if user == "Administrator" or checks.is_staff(user) or checks.enforcement_suspended():
        return True
    return CRM_AGENT in frappe.get_roles(user)


def guard_crm_page(context) -> None:
    """``/crm``: refuse a user who may not open the CRM (M1, feature "CRM")."""
    path = (getattr(frappe.local.request, "path", "") if getattr(frappe.local, "request", None) else "") or ""
    path = (context.get("path") if hasattr(context, "get") else None) or path
    path = path.strip("/")
    if not (path == "crm" or path.startswith("crm/")):
        return
    if checks.enforcement_suspended() or can_open_crm():
        return
    audit.record_refusal(audit.REFUSAL_FEATURE, "crm.core", doctype="CRM")
    frappe.throw(messages.render("M1", feature="CRM"), frappe.PermissionError)
