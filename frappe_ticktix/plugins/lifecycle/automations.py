"""Pausing what D28 pauses, and resuming it (WP6 §4).

Frappe has no run-time switch to mute notifications, report emails or assignment rules, so
the records are switched off and each change is remembered in ``Ticktix Paused Automation``.
Resuming switches back on only what we switched off, and only if it still holds our value.
"""

from __future__ import annotations

import frappe
from frappe.utils import now_datetime

from frappe_ticktix.plugins.entitlements import checks
from frappe_ticktix.plugins.lifecycle.actors import PAUSED_STATES

PAUSED = "Ticktix Paused Automation"
DEPRECIATION = "erpnext.assets.doctype.asset.depreciation.post_depreciation_entries"
#: Paused as well since PO-17 (4), 14 Dec 2026: they create documents and send marketing
#: mail. Stopping their scheduled jobs leaves the client's own Auto Repeat and Email Campaign
#: records untouched.
AUTO_REPEAT = "frappe.automation.doctype.auto_repeat.auto_repeat.make_auto_repeat_entry"
EMAIL_CAMPAIGN = "erpnext.crm.doctype.email_campaign.email_campaign.send_email_to_leads_or_contacts"
PAUSED_JOBS = (DEPRECIATION, AUTO_REPEAT, EMAIL_CAMPAIGN)

#: (doctype, field, value while running, value while paused, extra filters)
PAUSE_TARGETS = (
    ("Notification", "enabled", 1, 0, {"is_standard": 0}),
    ("Auto Email Report", "enabled", 1, 0, {}),
    ("Assignment Rule", "disabled", 0, 1, {}),
    ("Scheduled Job Type", "stopped", 0, 1, {"method": ("in", PAUSED_JOBS)}),
)


def pause(state: str) -> int:
    """Switch off what is running and remember it. Returns how many were switched off."""
    paused_for = "suspended" if state in ("suspended", "closed") else "read_only"
    n = 0
    for doctype, field, running, paused, extra in PAUSE_TARGETS:
        if not frappe.db.exists("DocType", doctype):
            continue
        for name in frappe.get_all(doctype, filters={field: running, **extra}, pluck="name"):
            frappe.db.set_value(doctype, name, field, paused, update_modified=False)
            frappe.get_doc(
                {
                    "doctype": PAUSED,
                    "ref_doctype": doctype,
                    "ref_name": name,
                    "fieldname": field,
                    "original_value": running,
                    "paused_value": paused,
                    "paused_for_state": paused_for,
                    "paused_at": now_datetime(),
                }
            ).insert(ignore_permissions=True)
            if doctype == "Notification":
                _clear_notification_cache(name)
            n += 1
    return n


def _clear_notification_cache(name: str) -> None:
    document_type = frappe.db.get_value("Notification", name, "document_type")
    try:
        frappe.client_cache.delete_value(f"notifications::{document_type}")
    except Exception:
        frappe.cache.delete_value(f"notifications::{document_type}")


def resume() -> int:
    n = 0
    for row in frappe.get_all(PAUSED, filters={"resumed_at": ("is", "not set")},
                              fields=["name", "ref_doctype", "ref_name", "fieldname", "original_value", "paused_value"]):
        if frappe.db.exists(row.ref_doctype, row.ref_name):
            if frappe.db.get_value(row.ref_doctype, row.ref_name, row.fieldname) == row.paused_value:
                frappe.db.set_value(row.ref_doctype, row.ref_name, row.fieldname, row.original_value, update_modified=False)
                if row.ref_doctype == "Notification":
                    _clear_notification_cache(row.ref_name)
                n += 1
        frappe.db.set_value(PAUSED, row.name, "resumed_at", now_datetime())
    return n


def _unresumed() -> bool:
    return bool(frappe.db.exists(PAUSED, {"resumed_at": ("is", "not set")}))


def apply(state: str | None = None) -> int:
    """Bring the site in line with the state: pause in read-only, suspended or closed;
    resume otherwise. Idempotent."""
    state = state or checks.subscription_state()
    if state in PAUSED_STATES:
        return pause(state)
    if _unresumed():
        return resume()
    return 0


def on_plan_change(old_plan=None, new_plan=None) -> None:
    """Called by ``plan._on_change`` when a changed plan is cached (WP1 has no decorator)."""
    old = old_plan.state if old_plan else "active"
    new = new_plan.state if new_plan else checks.subscription_state()
    if (old in PAUSED_STATES) != (new in PAUSED_STATES) or new in PAUSED_STATES:
        apply(new)
    _clear_banners()


def _clear_banners() -> None:
    from frappe_ticktix.plugins.lifecycle import banners

    banners.clear_cache()
    try:
        frappe.publish_realtime("ticktix_plan_changed", {}, after_commit=True)
    except Exception:
        pass


def reconcile() -> None:
    """Hourly: repairs a missed fetch."""
    if checks.is_control_plane():
        return
    apply()
    frappe.db.commit()
