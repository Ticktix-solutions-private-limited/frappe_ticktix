"""After Press installs frappe_whatsapp (WP7 §7.1). Idempotent."""

from __future__ import annotations

import frappe

APP = "frappe_whatsapp"
DONE = "ticktix_whatsapp_setup_done"
NOTIFICATIONS = {
    "Ticktix Ticket Raised": {"doctype_event": "After Insert", "template": "ticket_raised",
                              "condition": "doc.ticktix_contact_mobile"},
    # fires when last_agent_response changes (WP7 §7.2 Check: a Value Change event)
    "Ticktix Ticket Replied": {"doctype_event": "Value Change", "value_changed": "last_agent_response",
                               "template": "ticket_replied", "condition": "doc.ticktix_contact_mobile"},
    "Ticktix Ticket Resolved": {"doctype_event": "On Change", "template": "ticket_resolved",
                                "condition": "doc.ticktix_contact_mobile and doc.status_category == 'Resolved'"},
}


def installed() -> bool:
    return APP in frappe.get_installed_apps()


def _grant(doctype: str, role: str, **rights) -> None:
    from frappe.permissions import add_permission, update_permission_property

    if not frappe.db.exists("DocType", doctype) or not frappe.db.exists("Role", role):
        return
    add_permission(doctype, role, 0)
    for right, value in rights.items():
        update_permission_property(doctype, role, 0, right, value)


def set_notifications(enabled: bool) -> None:
    if not frappe.db.exists("DocType", "WhatsApp Notification"):
        return
    meta = frappe.get_meta("WhatsApp Notification")
    for name, spec in NOTIFICATIONS.items():
        if not frappe.db.exists("WhatsApp Notification", name):
            if not frappe.db.exists("WhatsApp Templates", spec["template"]):
                continue  # the client submits our wording to Meta first (D57)
            values = {k: v for k, v in {"reference_doctype": "HD Ticket", "field_name": "ticktix_contact_mobile",
                      "disabled": int(not enabled), **spec}.items() if meta.has_field(k)}
            doc = frappe.get_doc({"doctype": "WhatsApp Notification", "notification_name": name, **values})
            doc.name = name
            doc.insert(ignore_permissions=True, set_name=name)
        elif meta.has_field("disabled"):
            frappe.db.set_value("WhatsApp Notification", name, "disabled", int(not enabled))


def ensure_whatsapp_setup() -> None:
    if not installed():
        return
    try:
        from crm.api.whatsapp import add_roles

        add_roles()
    except Exception:
        pass
    _grant("WhatsApp Message", "CRM Agent", read=1, write=1, create=1)
    _grant("WhatsApp Templates", "CRM Agent", read=1)
    for role in ("Agent", "Agent Manager"):
        _grant("WhatsApp Message", role, read=1)
    from frappe_ticktix.plugins.entitlements import checks

    set_notifications(checks.has_feature("helpdesk.whatsapp_updates"))
    frappe.db.set_default(DONE, 1)


def hourly() -> None:
    """Picks up a Press install that ran no migrate."""
    if installed() and not frappe.db.get_default(DONE):
        ensure_whatsapp_setup()
