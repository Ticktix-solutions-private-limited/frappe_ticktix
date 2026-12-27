"""Payroll in read-only (WP6 §3.5, D14).

A pay period that ended on or before the last read-only day can still be processed and paid:
Payroll Entry, Salary Slip and their accounting entries, and since PO-17 (3) (14 Dec 2026) the
three records a run may need on the way: Additional Salary, Salary Withholding and Payroll
Correction, judged by the date that ties each to a pay period. Nothing in suspended.
"""

from __future__ import annotations

import frappe
from frappe.utils import getdate, nowdate

from frappe_ticktix.plugins.entitlements import checks
from frappe_ticktix.plugins.lifecycle import actors


def readonly_end():
    value = checks.get_plan().subscription.get("readonly_end")
    return getdate(value) if value else None


def _within(end_date) -> bool:
    last = readonly_end()
    return bool(last and end_date and getdate(end_date) <= last)


def trial_window_allows(doc) -> bool:
    """BR-8.1 T7 (banner B9): after a trial ends, a pay period that ended by the trial's last
    day can still be finished until ``payroll_finish_until``. Asked by the payroll feature gate.
    """
    until = checks.get_plan().payroll_finish_until
    if not until or getdate(nowdate()) > getdate(until):
        return False
    ends = [t.get("ends_on") for t in checks.trials(status="ended") if t.get("ends_on")]
    if not ends:
        return False
    last = max(getdate(e) for e in ends)
    if doc.doctype in ("Payroll Entry", "Salary Slip"):
        end = doc.get("end_date")
        if end and getdate(end) <= last:
            actors.set_context("payroll")
            return True
        return False
    return doc.doctype in ("Journal Entry", "GL Entry", "Payment Ledger Entry") and actors.inbound_context() == "payroll"


#: PO-17 (3): the date that ties each record to a pay period, in order of preference
PAYROLL_EXTRAS = {
    "Additional Salary": ("payroll_date", "from_date"),
    "Salary Withholding": ("from_date", "posting_date"),
    "Payroll Correction": ("payroll_date",),
}


def allows(doc) -> bool:
    if doc.doctype in PAYROLL_EXTRAS:
        date = next((doc.get(f) for f in PAYROLL_EXTRAS[doc.doctype] if doc.get(f)), None)
        return _within(date)
    if doc.doctype in ("Payroll Entry", "Salary Slip"):
        if _within(doc.get("end_date")):
            if doc.doctype == "Payroll Entry":
                actors.set_context("payroll")
            return True
        return False
    if doc.doctype == "Journal Entry":
        refs = [row for row in doc.get("accounts") or [] if row.get("reference_type")]
        if refs and all(row.reference_type == "Payroll Entry" for row in refs):
            ends = {frappe.db.get_value("Payroll Entry", row.reference_name, "end_date") for row in refs}
            if all(_within(end) for end in ends):
                actors.set_context("payroll")
                return True
    return False
