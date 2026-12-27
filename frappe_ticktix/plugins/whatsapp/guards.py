"""WhatsApp gates (WP7 §7.2, §7.3). Incoming messages are always stored (D28)."""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import audit, checks

KEYS = {"HD Ticket": "helpdesk.whatsapp_updates", "CRM Lead": "crm.whatsapp", "CRM Deal": "crm.whatsapp"}


def _interactive() -> bool:
    return bool(getattr(frappe.local, "request", None)) and not getattr(frappe.local, "job", None)


def before_insert(doc, method=None) -> None:
    if doc.get("type") != "Outgoing":
        return
    key = KEYS.get(doc.get("reference_doctype"))
    if not key or checks.has_feature(key):
        return
    audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype="WhatsApp Message")
    if doc.get("reference_doctype") == "HD Ticket" and not _interactive():
        # a notification fired from a job: not sent, no error to anyone
        raise frappe.ValidationError("ticktix: WhatsApp ticket updates are not in the plan")
    checks.refuse_feature(key, doctype="WhatsApp Message")


@frappe.whitelist()
def crm_whatsapp_installed() -> bool:
    if not checks.has_feature("crm.whatsapp"):
        return False
    from crm.api.whatsapp import is_whatsapp_installed

    return bool(is_whatsapp_installed())
