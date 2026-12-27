"""Suspended and closed: the paused contact page (WP6 §5, D14, D28, D30).

Only the client's own users are stopped. Staff and Administrator can sign in; inbound email,
the client's web forms and Helpdesk portal customers (Website Users) keep working.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import audit, checks, messages
from frappe_ticktix.plugins.lifecycle import actors

PAGE = "/ticktix-paused"

ALWAYS_OPEN = (
    "/api/method/frappe_ticktix.plugins.entitlements.api.refresh",
    "/api/method/frappe_ticktix.api.ticktix_login",
    "/api/method/frappe_ticktix.staff_login",
    "/api/method/frappe.integrations.oauth2_logins",
    "/api/method/login",
    "/api/method/logout",
    "/api/method/frappe.website.doctype.web_form.web_form.accept",
    "/assets/",
    "/files/",
    "/login",
    PAGE,
)


def paused_text() -> str:
    """P1 (unpaid invoice) or P1b (a free site paused for inactivity, D56)."""
    key = "P1b" if checks.get_plan().subscription.get("reason") == "inactive" else "P1"
    return messages.render(key)


def check_request() -> None:
    if checks.enforcement_suspended() or not checks.is_suspended():
        return
    request = getattr(frappe.local, "request", None)
    path = (getattr(request, "path", "") or "") if request else ""
    if path.startswith(ALWAYS_OPEN):
        return
    user = frappe.session.user
    if not actors.is_client_user(user):
        return  # staff, Administrator, Website Users; Guest meets the page's own login
    frappe.sessions.clear_sessions(user, force=True)
    audit.record_refusal(audit.REFUSAL_SUSPENDED, "platform.suspended")
    if not path.startswith("/api/"):
        # frappe.Redirect raised from a before_request hook is not handled in Frappe v16: it
        # reached the generic handler and showed "Server Error 301" (browser check, 14 Dec
        # 2026). A werkzeug HTTPException is returned as it is. Commit first: the request
        # handler rolls back on any exception, which would undo the sign-out and the record.
        from werkzeug.exceptions import HTTPException
        from werkzeug.utils import redirect

        frappe.local.flags.redirect_location = PAGE
        if not frappe.flags.in_test:
            frappe.db.commit()
        raise HTTPException(response=redirect(PAGE, 302))
    frappe.local.response["http_status_code"] = 403
    frappe.throw(paused_text(), frappe.PermissionError)
