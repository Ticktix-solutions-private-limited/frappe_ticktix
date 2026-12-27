"""
Plan changes (WP5 §8).

WP1 has no ``on_plan_change`` decorator; it calls ``plan._on_change(before, after)`` once a
changed plan is cached, and that calls :func:`limits_on_plan_change`. The settings undo is
captured there and then (before WP2's settings job forces the value); everything else runs in
:func:`reconcile` on the long queue. ``reconcile`` compares the plan with the site as it is,
so a missed call is repaired by ``jobs.daily_reconcile``.
"""

from __future__ import annotations

import json

import frappe
from frappe.utils import add_days, getdate, nowdate

from frappe_ticktix.plugins.entitlements import checks
from frappe_ticktix.plugins.limits import caps, downgrade, freeze

UNITS = {p: units for p, (_meter, units) in caps.PRODUCTS.items()}


def limits_on_plan_change(old_plan=None, new_plan=None) -> None:
    try:
        downgrade.capture()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Limits: capturing settings failed")
    frappe.enqueue(
        "frappe_ticktix.plugins.limits.handlers.reconcile",
        queue="long",
        job_id=f"ticktix_limits_reconcile-{frappe.local.site}",
        deduplicate=True,
        enqueue_after_commit=True,
    )


def _companies_with_limits(product: str) -> list[str | None]:
    """The site, plus each company that has a limit of its own on this meter (D34)."""
    meter = caps.PRODUCTS[product][0]
    out: list[str | None] = [None]
    for row in checks.get_plan().limit_rows(meter):
        if row.get("company"):
            out.append(row["company"])
    return list(dict.fromkeys(out))


def reconcile() -> dict:
    """Freeze what is over a cap, give back what we froze, the one-off downgrade actions and
    trial ends. Idempotent."""
    previous = frappe.flags.ticktix_limits_system
    frappe.flags.ticktix_limits_system = True
    done: dict = {"frozen": {}, "unfrozen": {}}
    try:
        held = deferred_hr_holdback()
        for product in caps.PRODUCTS:
            for company in _companies_with_limits(product):
                try:
                    n = freeze.freeze_over_cap(product, company, hold_back=held if product == "hr" else None)
                    if n:
                        downgrade.log("frozen", product=product, company=company, n=n,
                                      details={"cap": caps.cap_for(product, company)})
                        done["frozen"][product] = n
                    m = freeze.unfreeze(product, company)
                    if m:
                        downgrade.log("unfrozen", product=product, company=company, n=m)
                        done["unfrozen"][product] = m
                except Exception:
                    frappe.log_error(frappe.get_traceback(), f"Limits: reconcile {product}")
        downgrade.apply_feature_states()
        trial_end(done)
        frappe.db.commit()
    finally:
        frappe.flags.ticktix_limits_system = previous
    return done


# --------------------------------------------------------------------------------------
# Trials (§8.4)
# --------------------------------------------------------------------------------------


def _handled(kind: str, product: str, ends_on) -> bool:
    for row in frappe.get_all(downgrade.CHANGE, filters={"kind": kind, "product": product}, fields=["details"]):
        if (json.loads(row.details or "{}").get("date") or "") == str(ends_on):
            return True
    return False


def trial_end(done: dict | None = None) -> None:
    done = done or {}
    for trial in checks.trials():
        product, ends_on, status = trial.get("product"), trial.get("ends_on"), trial.get("status")
        if status == "ended" and not _handled("trial_ended", product, ends_on):
            downgrade.log(
                "trial_ended",
                product=product,
                n=(done.get("frozen") or {}).get(product, 0),
                details={
                    "plan": trial.get("plan"),
                    "previous_plan": trial.get("previous_plan"),
                    "n": (done.get("frozen") or {}).get(product, 0),
                    "units": UNITS.get(product),
                    "date": str(ends_on),
                    "payroll_date": checks.get_plan().payroll_finish_until,
                },
            )
        elif status == "converted" and not _handled("trial_converted", product, ends_on):
            downgrade.log("trial_converted", product=product, details={"plan": trial.get("plan"), "date": str(ends_on)})


def _hr_trial_end() -> str | None:
    for trial in checks.trials():
        if trial.get("product") == "hr" and trial.get("status") == "ended" and trial.get("ends_on"):
            return str(trial["ends_on"])
    return None


def deferred_hr_holdback() -> set[str]:
    """Employees whose last trial-month salary is still to be paid (T7): they are frozen the
    day after ``payroll_finish_until``, or once their slip is submitted (§8.4 step 3)."""
    until = checks.get_plan().payroll_finish_until
    ends_on = _hr_trial_end()
    if not until or not ends_on or getdate(nowdate()) > getdate(until):
        return set()
    if not frappe.db.exists("DocType", "Salary Structure Assignment"):
        return set()
    assigned = set(
        frappe.get_all(
            "Salary Structure Assignment",
            filters={"docstatus": 1, "from_date": ("<=", ends_on)},
            pluck="employee",
        )
    )
    paid = set(
        frappe.get_all(
            "Salary Slip",
            filters=[["docstatus", "=", 1], ["end_date", "<=", ends_on], ["end_date", ">=", add_days(ends_on, -31)]],
            pluck="employee",
        )
    )
    return assigned - paid
