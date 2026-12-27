"""The M1 / M2 page for the single-page apps and the portals (WP2 §8.4).

``/not-in-plan?key=<feature key>``. Shows Appendix B's M2 to the client's administrator and
M1 to everyone else, worked out by ``messages.feature_refused``. Text only: it never names
another product's plan.
"""

import frappe

from frappe_ticktix.plugins.entitlements import messages, registry

no_cache = 1


def get_context(context):
    key = frappe.form_dict.get("key") or ""
    if key not in registry.FEATURES_BY_KEY:
        key = ""
    context.no_cache = 1
    context.show_sidebar = False
    context.title = frappe._("Not in your plan")
    context.message = messages.feature_refused(key) if key else frappe._("This is not included in your plan.")
    return context
