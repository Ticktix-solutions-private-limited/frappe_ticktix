"""Work Site and what hangs off it (WP7 §3–§5, D39, D40)."""

import contextlib

import frappe


@contextlib.contextmanager
def system_write():
    """Our own set-up writing its standard records, which WP2's gate lets through."""
    previous = frappe.flags.get("ticktix_system_write")
    frappe.flags.ticktix_system_write = True
    try:
        yield
    finally:
        frappe.flags.ticktix_system_write = previous


def installed(app: str) -> bool:
    return app in frappe.get_installed_apps()


def has_feature(key: str) -> bool:
    from frappe_ticktix.plugins.entitlements import checks

    return checks.has_feature(key)
