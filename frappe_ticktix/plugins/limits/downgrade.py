"""
Moving down a paid tier: the one-off actions (WP5 §8.3, D43, technical notes §6.2a).

WP2's gates already refuse new use of a feature the plan no longer has. What is here is the
part a gate cannot do: switch something off once, keep the undo, and put it back when the
feature returns (an upgrade, or a higher-tier trial bought again). Every action writes a
``Ticktix Plan Change`` row of kind ``feature_off`` with the undo in ``details``.
"""

from __future__ import annotations

import json
from typing import Any, Callable

import frappe
from frappe.utils import add_days, getdate, now_datetime, nowdate

from frappe_ticktix.plugins.entitlements import checks

CHANGE = "Ticktix Plan Change"
REPAIR_DAYS = 30


# --------------------------------------------------------------------------------------
# Plan Change rows
# --------------------------------------------------------------------------------------


def log(kind: str, *, product: str | None = None, key: str | None = None, company: str | None = None,
        n: int | None = None, until=None, details: Any = None) -> str:
    doc = frappe.get_doc(
        {
            "doctype": CHANGE,
            "kind": kind,
            "product": product,
            "key": key,
            "company": company,
            "n": n or 0,
            "at": now_datetime(),
            "until": until,
            "details": json.dumps(details, default=str) if details is not None else None,
        }
    )
    doc.insert(ignore_permissions=True)
    return doc.name


def _open_row(key: str) -> dict | None:
    rows = frappe.get_all(
        CHANGE,
        filters={"kind": "feature_off", "key": key, "restored": 0},
        fields=["name", "details"],
        order_by="creation desc",
        limit=1,
    )
    return rows[0] if rows else None


# --------------------------------------------------------------------------------------
# The actions: each returns the undo (or None when there was nothing to do), and a restore
# --------------------------------------------------------------------------------------


def _single(doctype: str, field: str):
    if not frappe.db.exists("DocType", doctype):
        return None
    return frappe.db.get_single_value(doctype, field)


def _set_single(doctype: str, field: str, value) -> None:
    frappe.db.set_single_value(doctype, field, value)


def _teams_off() -> dict | None:
    """Every agent sees every team's tickets (``restrict_tickets_by_agent_group`` = 0), the
    other teams' assignment rules are disabled and the earliest team is the default (D53)."""
    if not frappe.db.exists("DocType", "HD Team"):
        return None
    old = _single("HD Settings", "restrict_tickets_by_agent_group")
    undo: dict[str, Any] = {"restrict_tickets_by_agent_group": old, "rules": [], "teams": []}
    if old:
        _set_single("HD Settings", "restrict_tickets_by_agent_group", 0)

    default = default_team_name()
    for team in frappe.get_all("HD Team", filters={"disabled": 0}, fields=["name", "assignment_rule"]):
        if team.name == default:
            continue
        if team.assignment_rule and not frappe.db.get_value("Assignment Rule", team.assignment_rule, "disabled"):
            frappe.db.set_value("Assignment Rule", team.assignment_rule, "disabled", 1)
            undo["rules"].append(team.assignment_rule)
        # Helpdesk's own two teams, never used: switched off (D53)
        if team.name in ("Billing", "Product Experts") and not frappe.db.exists("HD Ticket", {"agent_group": team.name}):
            frappe.db.set_value("HD Team", team.name, "disabled", 1)
            undo["teams"].append(team.name)
    return undo


def _teams_on(undo: dict) -> None:
    if undo.get("restrict_tickets_by_agent_group"):
        _set_single("HD Settings", "restrict_tickets_by_agent_group", undo["restrict_tickets_by_agent_group"])
    for rule in undo.get("rules") or []:
        if frappe.db.exists("Assignment Rule", rule):
            frappe.db.set_value("Assignment Rule", rule, "disabled", 0)
    for team in undo.get("teams") or []:
        if frappe.db.exists("HD Team", team):
            frappe.db.set_value("HD Team", team, "disabled", 0)


def _client_fields(doctype: str) -> list[str]:
    """Custom Fields the client made: not from an app's fixtures or install code."""
    return frappe.get_all(
        "Custom Field",
        filters={"dt": doctype, "read_only": 0, "is_system_generated": 0, "module": ("is", "not set")},
        pluck="name",
    )


def _custom_fields_off() -> dict | None:
    names = _client_fields("HD Ticket")
    for name in names:
        frappe.db.set_value("Custom Field", name, "read_only", 1)
    if names:
        frappe.clear_cache(doctype="HD Ticket")
    return {"fields": names}


def _custom_fields_on(undo: dict) -> None:
    for name in undo.get("fields") or []:
        if frappe.db.exists("Custom Field", name):
            frappe.db.set_value("Custom Field", name, "read_only", 0)
    frappe.clear_cache(doctype="HD Ticket")


def _whatsapp_off(reference_doctypes: tuple[str, ...]) -> Callable[[], dict | None]:
    def off() -> dict | None:
        doctype = "WhatsApp Notification"
        if not frappe.db.exists("DocType", doctype):
            return None  # frappe_whatsapp is not installed
        meta = frappe.get_meta(doctype)
        if not (meta.has_field("reference_doctype") and meta.has_field("disabled")):
            return None
        names = frappe.get_all(
            doctype, filters={"reference_doctype": ("in", reference_doctypes), "disabled": 0}, pluck="name"
        )
        for name in names:
            frappe.db.set_value(doctype, name, "disabled", 1)
        return {"notifications": names}

    return off


def _whatsapp_on(undo: dict) -> None:
    for name in undo.get("notifications") or []:
        if frappe.db.exists("WhatsApp Notification", name):
            frappe.db.set_value("WhatsApp Notification", name, "disabled", 0)


def _hierarchy_off() -> dict | None:
    old = _single("FCRM Settings", "enable_sales_hierarchy")
    if old is None:
        return None
    if old:
        _set_single("FCRM Settings", "enable_sales_hierarchy", 0)
    return {"enable_sales_hierarchy": old}


def _hierarchy_on(undo: dict) -> None:
    if undo.get("enable_sales_hierarchy"):
        _set_single("FCRM Settings", "enable_sales_hierarchy", undo["enable_sales_hierarchy"])


#: key: (switch off, put back). The settings ones are captured at once in the request that
#: sees the plan change (``capture``), before WP2's settings job forces the value.
ACTIONS: dict[str, tuple[Callable[[], dict | None], Callable[[dict], None]]] = {
    "helpdesk.teams": (_teams_off, _teams_on),
    "helpdesk.custom_fields": (_custom_fields_off, _custom_fields_on),
    "helpdesk.whatsapp_updates": (_whatsapp_off(("HD Ticket",)), _whatsapp_on),
    "crm.sales_hierarchy": (_hierarchy_off, _hierarchy_on),
    "crm.whatsapp": (_whatsapp_off(("CRM Lead", "CRM Deal")), _whatsapp_on),
}

#: Keys whose undo is a settings value WP2's enforcer will overwrite
SETTINGS_KEYS = ("helpdesk.teams", "crm.sales_hierarchy")


def capture() -> None:
    """Run the settings actions now, while the old values are still in the database."""
    for key in SETTINGS_KEYS:
        _apply_one(key)


def _apply_one(key: str) -> None:
    off, on = ACTIONS[key]
    row = _open_row(key)
    if not checks.has_feature(key):
        if row:
            return
        undo = off()
        if undo is not None:
            log("feature_off", key=key, product=key.split(".")[0], details=undo)
    elif row:
        on(json.loads(row.details or "{}"))
        frappe.db.set_value(CHANGE, row.name, "restored", 1)


def apply_feature_states() -> None:
    for key in ACTIONS:
        try:
            _apply_one(key)
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Limits: downgrade action {key}")
    _repair_window()


# --------------------------------------------------------------------------------------
# Repair window (asset.repair off: open repairs may be finished for 30 days)
# --------------------------------------------------------------------------------------


def _repair_window() -> None:
    if not frappe.db.exists("DocType", "Asset Repair"):
        return
    if checks.has_feature("asset.repair"):
        return
    if frappe.db.exists(CHANGE, {"kind": "repair_window", "restored": 0}):
        return
    open_repairs = frappe.get_all(
        "Asset Repair",
        or_filters={"docstatus": 0, "repair_status": "Pending"},
        filters={"docstatus": ("<", 2)},
        pluck="name",
    )
    if open_repairs:
        log("repair_window", product="asset", key="asset.repair", until=add_days(nowdate(), REPAIR_DAYS),
            details={"repairs": open_repairs})


def repair_window_allows(doc, ptype: str) -> bool:
    """An Asset Repair named in an open repair window may be read, edited, submitted,
    cancelled or deleted until the window ends. Never created."""
    if doc.doctype != "Asset Repair" or ptype not in ("read", "write", "submit", "cancel", "delete"):
        return False
    if not doc.get("name"):
        return False
    for row in frappe.get_all(CHANGE, filters={"kind": "repair_window", "restored": 0}, fields=["until", "details"]):
        if row.until and getdate(row.until) < getdate(nowdate()):
            continue
        if doc.name in (json.loads(row.details or "{}").get("repairs") or []):
            return True
    return False


def close_repair_windows() -> int:
    rows = frappe.get_all(CHANGE, filters={"kind": "repair_window", "restored": 0, "until": ("<", nowdate())}, pluck="name")
    for name in rows:
        frappe.db.set_value(CHANGE, name, "restored", 1)
    return len(rows)


# --------------------------------------------------------------------------------------
# Hooks
# --------------------------------------------------------------------------------------


def maintenance_log_guard(doc, method=None) -> None:
    """No new maintenance task without ``asset.maintenance``; this also stops ERPNext's own
    ``update_maintenance_log`` creating them."""
    if frappe.flags.ticktix_limits_system or checks.enforcement_suspended():
        return
    if not checks.has_feature("asset.maintenance"):
        from frappe_ticktix.plugins.entitlements import messages
        from frappe_ticktix.plugins.limits.caps import refuse
        from frappe_ticktix.plugins.entitlements import audit

        refuse("asset.maintenance", "M1", kind=audit.REFUSAL_FEATURE, doctype=doc.doctype,
               exc=frappe.PermissionError, feature=messages.feature_label("asset.maintenance"))


def default_team_name() -> str | None:
    rows = frappe.get_all("HD Team", filters={"disabled": 0}, pluck="name", order_by="creation asc", limit=1)
    return rows[0] if rows else None


def default_team(doc, method=None) -> None:
    """D53: while ``helpdesk.teams`` is off, a new ticket goes to the default team."""
    if checks.enforcement_suspended() or checks.has_feature("helpdesk.teams"):
        return
    team = default_team_name()
    if doc.get("agent_group") and team and doc.agent_group != team:
        doc.agent_group = team
