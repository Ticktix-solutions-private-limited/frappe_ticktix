"""Banners in the Helpdesk, CRM and HR apps (WP6 §6.5).

Their pages are built from each app's own ``index.html``, which does not print
``web_include_js``, so the banner script is added to the page on its way out.
"""

from __future__ import annotations

import frappe

SPA_PREFIXES = ("/helpdesk", "/crm", "/hrms", "/hr")
SCRIPT = '<script src="/assets/frappe_ticktix/js/ticktix_spa_banners.js?v={v}" defer></script>'


def _is_spa(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in SPA_PREFIXES)


def add_banner_script(response=None, request=None) -> None:
    request = request or getattr(frappe.local, "request", None)
    if response is None or request is None:
        return
    try:
        if request.method != "GET" or response.status_code != 200:
            return
        if not (response.content_type or "").startswith("text/html"):
            return
        if not _is_spa(request.path or "") or frappe.session.user == "Guest":
            return
        body = response.get_data(as_text=True)
        if "</body>" not in body or "ticktix_spa_banners.js" in body:
            return
        from frappe_ticktix import __version__ as version

        response.set_data(body.replace("</body>", SCRIPT.format(v=version) + "</body>", 1))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Lifecycle: banner script injection failed")
