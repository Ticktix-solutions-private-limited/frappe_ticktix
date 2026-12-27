"""The staff member's waiting page while the client decides (WP6 §8.3, D21)."""

import frappe

from frappe_ticktix.plugins.entitlements import checks, messages, staff
from frappe_ticktix.plugins.lifecycle.approval import closes_text

no_cache = 1


def get_context(context):
    name = staff._session_value(staff.AWAITING_KEY)
    if frappe.session.user == "Guest" or not name:
        frappe.local.flags.redirect_location = "/app"
        raise frappe.Redirect
    requested_at = frappe.db.get_value("Ticktix Access Request", name, "requested_at")
    context.no_cache = 1
    context.show_sidebar = False
    context.title = messages.text("staff_waiting_title")
    context.message = messages.text(
        "staff_waiting",
        client=frappe.db.get_single_value("System Settings", "app_name") or frappe.local.site,
        time=closes_text(requested_at),
    )
    return context
