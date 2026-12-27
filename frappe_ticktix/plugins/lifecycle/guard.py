"""The lifecycle write guard (WP6 §3.4): read-only, suspended and closed.

Registered on every write event of ``doc_events["*"]``. Only the client's own users are
stopped; inbound channels, check-ins and payroll for a finished pay period go through (D28,
D14). Live tracking is refused for everyone.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import audit, checks, messages
from frappe_ticktix.plugins.lifecycle import actors, payroll

#: Writes that are not the client changing data
ALWAYS_ALLOWED = frozenset(
    {
        "Version", "Error Log", "Scheduled Job Log", "Access Log", "Activity Log", "Route History",
        "Notification Log", "Email Queue", "Email Queue Recipient", "Prepared Report",
        "Deleted Document", "Sessions", "Data Import Log",
    }
)
LIVE_TRACKING = frozenset({"Live GEO Tracking"})


def _allowed_always(doc) -> bool:
    if doc.doctype in ALWAYS_ALLOWED or doc.doctype.startswith(("Ticktix ", "TickTix ")):
        return True
    from frappe_ticktix.plugins.entitlements.guards.docs import internal_doctypes

    # WP1's list: the framework's bookkeeping and every doctype an app calls a log
    if doc.doctype in internal_doctypes() and doc.doctype not in LIVE_TRACKING:
        return True
    if doc.doctype == "File" and doc.get("attached_to_doctype") == "Prepared Report":
        return True
    if doc.doctype == "Communication" and doc.flags.get("in_receive"):
        return True
    if doc.doctype == "Comment" and doc.get("comment_type") == "Info" and not actors.is_client_user():
        return True
    return False


def refuse(key: str = "platform.read_only", doctype: str | None = None) -> None:
    audit.record_refusal(audit.REFUSAL_READ_ONLY, key, doctype=doctype)
    frappe.throw(messages.render("M7"), frappe.PermissionError, title=messages.title("M7"))


def check_write(doc, method=None) -> None:
    state = checks.subscription_state()
    if state not in actors.PAUSED_STATES:
        return
    if checks.enforcement_suspended():
        return
    if _allowed_always(doc):
        return
    if doc.doctype in LIVE_TRACKING:
        refuse("hr.live_tracking", doc.doctype)
    if not actors.is_client_user():
        if frappe.session.user == "Guest" and not actors.inbound_context():
            refuse(doctype=doc.doctype)
        return
    if actors.inbound_context():
        return
    if doc.doctype == "Employee Checkin" and (method == "before_insert" or (method == "validate" and doc.is_new())):
        actors.set_context("checkin")
        return
    if state == "read_only" and payroll.allows(doc):
        return
    refuse(doctype=doc.doctype)
