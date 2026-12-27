"""The paused contact page (WP6 §5, Appendix B.4): P1, or P1b for a free site paused for
inactivity (D56). Shown to the client's users while the account is suspended or closed."""

import frappe

from frappe_ticktix.plugins.entitlements import messages
from frappe_ticktix.plugins.lifecycle.suspended import paused_text

no_cache = 1


def get_context(context):
    context.no_cache = 1
    context.show_sidebar = False
    context.title = messages.text("paused_title")
    context.message = paused_text()
    return context
