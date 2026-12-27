"""Daily jobs (WP5 §8.5)."""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import checks


def daily_reconcile() -> None:
    if checks.is_control_plane():
        return
    from frappe_ticktix.plugins.limits import downgrade, handlers

    handlers.reconcile()
    downgrade.close_repair_windows()


def deferred_hr_freeze() -> None:
    """Freeze the employees held back for the trial's last payroll, once paid or past the date.

    ``reconcile`` holds back only while they are unpaid and the date has not passed, so running
    the hr part of it again freezes them now.
    """
    if checks.is_control_plane():
        return
    from frappe_ticktix.plugins.limits import downgrade, freeze, handlers

    previous = frappe.flags.ticktix_limits_system
    frappe.flags.ticktix_limits_system = True
    try:
        held = handlers.deferred_hr_holdback()
        for company in handlers._companies_with_limits("hr"):
            n = freeze.freeze_over_cap("hr", company, hold_back=held)
            if n:
                downgrade.log("frozen", product="hr", company=company, n=n, details={"deferred": True})
        frappe.db.commit()
    finally:
        frappe.flags.ticktix_limits_system = previous
