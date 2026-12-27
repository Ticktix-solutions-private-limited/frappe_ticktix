"""
Write guards that depend on more than the doctype (WP2 §6).

Each is a ``doc_events`` handler. Like the generic write guard they run whatever the route,
with ``ignore_permissions`` or without, and stand down for Ticktix staff, installs, migrates
and patches. Every refusal names the feature and is counted.

* W-6   self-service: an employee asking for attendance or comp-off, or editing their own
        profile, needs ``hr.self_service`` (D29). HR staff are ``hr.core``.
* W-11  a second enabled Helpdesk team needs ``helpdesk.teams`` (D40, scenario 27).
* W-17  custom DocTypes up to ``custom.doctypes`` (D15).
* W-19  an Assignment Rule whose product's assignment key is off is saved switched off,
        never refused, so nothing a client typed is lost. Helpdesk's own rules are left alone.
* W-20  an API key set on a user needs ``platform.integrations``.
"""

from __future__ import annotations

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, checks, messages

#: The keys behind assignment rules, by the doctype they assign (W-19)
ASSIGNMENT_KEYS = {
    "HD Ticket": "helpdesk.assignment",
    "CRM Lead": "crm.assignment",
    "CRM Deal": "crm.assignment",
}

#: Roles that make someone HR staff rather than an employee serving themselves (W-6)
HR_ROLES = frozenset({"HR User", "HR Manager", "System Manager"})


def _standing_down() -> bool:
    return checks.enforcement_suspended() or checks.is_staff()


def _refuse(key: str, doctype: str) -> None:
    audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype=doctype)
    checks.refuse_feature(key, doctype=doctype)


# ------------------------------------------------------------------------------ W-6


def _serving_themselves() -> bool:
    roles = set(frappe.get_roles())
    return "Employee" in roles and not (roles & HR_ROLES)


def self_service(doc, method=None) -> None:
    """Attendance Request and Compensatory Leave Request, ``before_insert``."""
    if _standing_down() or checks.has_feature("hr.self_service"):
        return
    if _serving_themselves():
        _refuse("hr.self_service", doc.doctype)


def self_service_profile(doc, method=None) -> None:
    """Employee ``validate``: an employee editing their own record."""
    if doc.is_new() or _standing_down() or checks.has_feature("hr.self_service"):
        return
    if doc.get("user_id") == frappe.session.user and _serving_themselves():
        _refuse("hr.self_service", doc.doctype)


# ------------------------------------------------------------------------------ W-11


def hd_team(doc, method=None) -> None:
    """HD Team ``before_insert`` and ``validate``: one enabled team without ``helpdesk.teams``."""
    if _standing_down() or checks.has_feature("helpdesk.teams") or doc.get("disabled"):
        return
    if not doc.is_new() and not doc.has_value_changed("disabled"):
        return
    others = frappe.db.count("HD Team", {"disabled": 0, "name": ("!=", doc.name or "")})
    if others >= 1:
        _refuse("helpdesk.teams", doc.doctype)


# ------------------------------------------------------------------------------ W-17


def custom_doctype(doc, method=None) -> None:
    """DocType ``before_insert``: custom DocTypes up to the plan's allowance."""
    if not doc.get("custom") or _standing_down():
        return
    limit = checks.get_limit("custom.doctypes")
    if limit is None or limit.get("value") is None:
        return
    if frappe.db.count("DocType", {"custom": 1}) >= int(limit["value"]):
        audit.record_refusal(audit.REFUSAL_FEATURE, "custom.build", doctype=doc.doctype)
        frappe.throw(messages.render("M4", units=_("custom forms")), checks.FeatureNotInPlan)


# ------------------------------------------------------------------------------ W-19


def _made_by_helpdesk(doc) -> bool:
    """Helpdesk creates one rotation per team and a base one when it installs or adds a team."""
    name = doc.name or doc.get("__newname") or ""
    return name == "Support Rotation" or name.endswith(" - Support Rotation")


#: Rules the plan switched off, kept so an upgrade switches them back on (D13: upgrading
#: restores everything at once). A rule the client switched off themselves is never listed.
SWITCHED_RULES = "ticktix_plan_switched_rules"


def _switched() -> set[str]:
    return set(frappe.parse_json(frappe.db.get_default(SWITCHED_RULES) or "[]"))


def _remember(names: set[str]) -> None:
    frappe.db.set_default(SWITCHED_RULES, frappe.as_json(sorted(names)))


def assignment_key(document_type: str | None) -> str:
    return ASSIGNMENT_KEYS.get(document_type or "", "custom.build")


def assignment_rule(doc, method=None) -> None:
    """Assignment Rule ``validate``: saved switched off when its key is off.

    Helpdesk's own "Support Rotation" rules follow ``helpdesk.assignment`` like any other
    (D40: assignment rules are Starter and up; PO-8, 14 Dec 2026). Helpdesk saves them itself
    when it installs or adds a team, so they are switched off quietly, with no refusal shown.
    """
    if doc.get("disabled") or _standing_down():
        return
    key = assignment_key(doc.get("document_type"))
    if checks.has_feature(key):
        return
    doc.disabled = 1
    if _made_by_helpdesk(doc):
        _remember(_switched() | {doc.name or doc.get("__newname")})
        return
    audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype=doc.doctype)
    frappe.msgprint(messages.feature_refused(key), indicator="orange", alert=True)


def disable_assignment_rules() -> int:
    """On a plan change: rules whose key is now off are switched off, and rules the plan
    switched off earlier whose key is back on are switched on again (§7.3, D13)."""
    if checks.enforcement_suspended():
        return 0
    changed = 0
    switched = _switched()
    for row in frappe.get_all(
        "Assignment Rule", filters={"disabled": 0}, fields=["name", "document_type"]
    ):
        if checks.has_feature(assignment_key(row.document_type)):
            continue
        frappe.db.set_value("Assignment Rule", row.name, "disabled", 1, update_modified=False)
        switched.add(row.name)
        changed += 1
    for row in frappe.get_all(
        "Assignment Rule",
        filters={"disabled": 1, "name": ("in", list(switched) or [""])},
        fields=["name", "document_type"],
    ):
        if checks.has_feature(assignment_key(row.document_type)):
            frappe.db.set_value("Assignment Rule", row.name, "disabled", 0, update_modified=False)
            switched.discard(row.name)
            changed += 1
    existing = set(frappe.get_all("Assignment Rule", pluck="name"))
    _remember(switched & existing)
    return changed


# ------------------------------------------------------------------------------ W-20


def api_key(doc, method=None) -> None:
    """User ``validate``: an API key set by the client needs ``platform.integrations``."""
    if not doc.get("api_key") or _standing_down() or checks.has_feature("platform.integrations"):
        return
    if doc.is_new() or doc.has_value_changed("api_key"):
        _refuse("platform.integrations", doc.doctype)
