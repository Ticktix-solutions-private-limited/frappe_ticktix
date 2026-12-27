"""Who sees a Work Site (WP7 §3.4). The plan gate is WP2's (any of three keys)."""

import frappe


def query_conditions(user: str | None = None, doctype: str | None = None) -> str:
    """Customers never read Work Site directly; their option lists come from ``ticket.py``."""
    user = user or frappe.session.user
    if user == "Administrator":
        return ""
    if frappe.db.get_value("User", user, "user_type") == "Website User":
        return "1=0"
    return ""
