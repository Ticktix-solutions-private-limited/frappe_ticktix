"""
The three single-page apps: ``/helpdesk``, ``/crm`` and ``/hrms`` (WP2 §8.3, F12).

Helpdesk checks nothing when its page is served and the HR app checks nothing at all, so a
client who has not bought the product would still get the app shell. ``route_guard`` sends
them to the M1 page instead. Inside the HR app the tabs are hard-coded (F13), so
``inject_script`` adds a small script that hides the ones the plan does not include, and the
guard sends a direct link to one back to the home page.

The script is cosmetic. The server gate on each method and doctype is the lock (BR-5.1).
"""

from __future__ import annotations

import json
from urllib.parse import quote

import frappe

from frappe_ticktix.plugins.entitlements import checks

#: app path -> how to tell the product is bought, and the key the M1 page names
APPS = {
    "/helpdesk": ("helpdesk.core", lambda: checks.has_feature("helpdesk.core")),
    "/crm": ("crm.core", lambda: checks.has_feature("crm.core")),
    "/hrms": ("hr.core", lambda: checks.has_product("hr")),
}

#: HR app routes, by the key that must be on (``hrms/frontend/src/router/*.js``)
HRMS_ROUTES = {
    "salary-slips": "payroll.core",
    "expense-claims": "hr.expenses",
    "employee-advances": "hr.expenses",
    "shift-requests": "hr.shift_roster",
    "shift-assignments": "hr.shift_roster",
    "attendance-requests": "hr.self_service",
    "compensatory-leave-requests": "hr.self_service",
}

NOT_IN_PLAN = "/not-in-plan"


def _app_of(path: str) -> str | None:
    for app in APPS:
        if path == app or path.startswith(app + "/"):
            return app
    return None


def _standing_down() -> bool:
    if checks.enforcement_suspended() or checks.is_staff():
        return True
    plan = checks.get_plan()
    # A site with no plan yet shows banner B8 everywhere; there is nothing to gate (TN §2.1).
    return not plan.provisioned


def hidden_hrms_routes() -> list[str]:
    from frappe_ticktix.plugins.entitlements.guards import kept_records

    return sorted(
        route
        for route, key in HRMS_ROUTES.items()
        if not checks.has_feature(key)
        # D69: an employee still sees their own old payslips
        and not (route in kept_records.PWA_VIEW_DOCTYPES and kept_records.readable(kept_records.PWA_VIEW_DOCTYPES[route]))
    )


def route_guard() -> None:
    """``before_request``: an app the plan does not carry goes to the M1 page."""
    request = getattr(frappe.local, "request", None)
    if request is None or request.method != "GET":
        return
    path = request.path or ""
    app = _app_of(path)
    if not app or _standing_down():
        return

    key, bought = APPS[app]
    if not bought():
        _redirect(f"{NOT_IN_PLAN}?key={quote(key)}")

    if app == "/hrms":
        parts = path.split("/")
        if any(part in hidden_hrms_routes() for part in parts):
            _redirect("/hrms/home")


def _redirect(location: str) -> None:
    # Frappe hands a werkzeug HTTPException's own response straight back (app.py), which is
    # the one way to answer from ``before_request`` with a plain 302.
    from werkzeug.exceptions import HTTPException
    from werkzeug.utils import redirect

    raise HTTPException(response=redirect(location, 302))


def inject_script(response=None, request=None) -> None:
    """``after_request``: the HR app gets the list of routes to hide."""
    request = request or getattr(frappe.local, "request", None)
    if response is None or request is None:
        return
    if _app_of(request.path or "") != "/hrms":
        return
    if not (response.content_type or "").startswith("text/html"):
        return
    try:
        if _standing_down():
            return
        hidden = hidden_hrms_routes()
        if not hidden:
            return
        body = response.get_data(as_text=True)
        if "</head>" not in body:
            return
        tag = (
            f"<script>window.ticktix_spa={json.dumps({'hidden': hidden})}</script>"
            '<script src="/assets/frappe_ticktix/js/ticktix_spa_gate.js"></script>'
        )
        response.set_data(body.replace("</head>", tag + "</head>", 1))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: SPA script injection failed")


# --------------------------------------------------------------------------------------
# CRM asks whether WhatsApp and calling are on, and hides its own tabs when they are not
# --------------------------------------------------------------------------------------


@frappe.whitelist()
def crm_whatsapp_enabled():
    if not checks.has_feature("crm.whatsapp"):
        return False
    from crm.api.whatsapp import is_whatsapp_enabled

    return is_whatsapp_enabled()


@frappe.whitelist()
def crm_calls_enabled():
    from crm.integrations.api import is_call_integration_enabled

    answer = is_call_integration_enabled()
    if not checks.has_feature("crm.telephony") and isinstance(answer, dict):
        integrations = answer.get("integrations") or {}
        answer["integrations"] = {name: False for name in integrations}
    return answer
