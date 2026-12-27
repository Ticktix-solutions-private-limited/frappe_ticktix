"""
Multiple currencies (``erp.multi_currency``), when the plan does not include it (PO-10).

* **Nothing new in another currency.** An account, customer or supplier, or a quotation,
  order, delivery, receipt, invoice, payment, journal entry, dunning or revaluation in a
  currency other than the company's is refused. Accounts Settings' one multi-currency switch
  is forced off by the settings guard.
* **What already exists is read-only** (BR-7.3): a foreign-currency record cannot be edited,
  submitted or cancelled.
* **Open invoices can be settled for 30 days** (PO-10, 14 Dec 2026, like D43's repair
  window). When the feature goes off, the foreign-currency invoices still unpaid are listed.
  For 30 days those, and only those, can be paid, written off, returned, revalued, chased or
  cancelled. Nothing new can be started from them.

Ticktix staff, installs, migrates and patches stand down, as for every write guard.
"""

from __future__ import annotations

import frappe
from frappe.utils import add_days, getdate, today

from frappe_ticktix.plugins.entitlements import audit, checks

KEY = "erp.multi_currency"
WINDOW_DAYS = 30

#: Where the window is kept: ``{"from", "until", "invoices": ["Sales Invoice|SINV-0001", ...]}``
WINDOW = "ticktix_currency_window"

INVOICES = ("Sales Invoice", "Purchase Invoice")

#: Transactions with a ``currency`` and a ``company``
TRANSACTIONS = (
    "Quotation",
    "Sales Order",
    "Delivery Note",
    "Sales Invoice",
    "POS Invoice",
    "Supplier Quotation",
    "Purchase Order",
    "Purchase Receipt",
    "Purchase Invoice",
    "Dunning",
)

#: Every doctype this guard is wired to (hooks.py)
GUARDED = TRANSACTIONS + (
    "Payment Entry",
    "Journal Entry",
    "Exchange Rate Revaluation",
    "Account",
    "Customer",
    "Supplier",
)


def _off() -> bool:
    if checks.enforcement_suspended() or checks.is_staff():
        return False
    return not checks.has_feature(KEY)


def _company_currency(company: str | None) -> str | None:
    if not company:
        return None
    return frappe.get_cached_value("Company", company, "default_currency")


def _all_company_currencies() -> set[str]:
    return set(frappe.get_all("Company", pluck="default_currency")) - {None, ""}


# ---------------------------------------------------------------------------- the window


def open_foreign_invoices() -> list[str]:
    """Submitted invoices in another currency with something still to pay or receive."""
    names = []
    for doctype in INVOICES:
        rows = frappe.db.sql(
            f"""select inv.name from `tab{doctype}` inv
                join tabCompany co on co.name = inv.company
                where inv.docstatus = 1 and inv.outstanding_amount != 0
                  and inv.currency != co.default_currency""",
        )
        names += [f"{doctype}|{row[0]}" for row in rows]
    return sorted(names)


def window() -> dict:
    """The settling window, opened the first time it is needed after the feature goes off."""
    stored = frappe.parse_json(frappe.db.get_default(WINDOW) or "null")
    if stored:
        return stored
    start = today()
    stored = {
        "from": start,
        "until": str(add_days(start, WINDOW_DAYS)),
        "invoices": open_foreign_invoices(),
    }
    frappe.db.set_default(WINDOW, frappe.as_json(stored))
    return stored


def sync_window() -> None:
    """On a plan change: open the window when the feature goes off, forget it when it is on."""
    if checks.enforcement_suspended():
        return
    if checks.has_feature(KEY):
        frappe.db.set_default(WINDOW, "")
    else:
        window()


def _settling(doctype: str, name: str | None) -> bool:
    """``doctype``/``name`` is a listed invoice and the window is still running."""
    if not name:
        return False
    current = window()
    return getdate(today()) <= getdate(current["until"]) and f"{doctype}|{name}" in current["invoices"]


# ---------------------------------------------------------------------------- the checks


def _refuse(doc) -> None:
    audit.record_refusal(audit.REFUSAL_FEATURE, KEY, doctype=doc.doctype)
    checks.refuse_feature(KEY, doctype=doc.doctype)


def _foreign(doc) -> bool:
    """Whether ``doc`` is in a currency other than its company's."""
    if doc.doctype in TRANSACTIONS:
        home = _company_currency(doc.get("company"))
        return bool(home and doc.get("currency") and doc.currency != home)
    if doc.doctype == "Payment Entry":
        home = _company_currency(doc.get("company"))
        return bool(home) and any(
            c and c != home for c in (doc.get("paid_from_account_currency"), doc.get("paid_to_account_currency"))
        )
    if doc.doctype == "Journal Entry":
        return bool(doc.get("multi_currency"))
    if doc.doctype == "Exchange Rate Revaluation":
        return True
    if doc.doctype == "Account":
        home = _company_currency(doc.get("company"))
        return bool(home and doc.get("account_currency") and doc.account_currency != home)
    if doc.doctype in ("Customer", "Supplier"):
        currency = doc.get("default_currency")
        return bool(currency) and currency not in _all_company_currencies()
    return False


def _settles_listed_invoices(doc) -> bool:
    """A record that only settles invoices listed in the window (PO-10)."""
    if doc.doctype in INVOICES:
        # The invoice itself may be cancelled; a return may be made against it
        if doc.get("is_return"):
            return _settling(doc.doctype, doc.get("return_against"))
        return _settling(doc.doctype, doc.name)
    if doc.doctype == "Payment Entry":
        refs = [(r.reference_doctype, r.reference_name) for r in doc.get("references") or []]
        return bool(refs) and all(_settling(dt, name) for dt, name in refs)
    if doc.doctype == "Journal Entry":
        refs = [
            (r.reference_type, r.reference_name)
            for r in doc.get("accounts") or []
            if r.get("reference_type") and r.get("reference_name")
        ]
        return bool(refs) and all(
            _settling(dt, name) or (dt == "Exchange Rate Revaluation" and _in_window())
            for dt, name in refs
        )
    if doc.doctype == "Exchange Rate Revaluation":
        return _in_window() and bool(window()["invoices"])
    if doc.doctype == "Dunning":
        rows = [r.sales_invoice for r in doc.get("overdue_payments") or []]
        return bool(rows) and all(_settling("Sales Invoice", name) for name in rows)
    return False


def _in_window() -> bool:
    return getdate(today()) <= getdate(window()["until"])


def _changed_into_foreign(doc) -> bool:
    """For masters: new in another currency, or just moved to one."""
    if doc.is_new():
        return True
    field = "account_currency" if doc.doctype == "Account" else "default_currency"
    return doc.has_value_changed(field)


def validate(doc, method=None) -> None:
    """``validate`` (save and submit) of every guarded doctype."""
    if not _off() or not _foreign(doc):
        return
    if doc.doctype in ("Account", "Customer", "Supplier"):
        # An existing account or party in another currency keeps working for what is
        # already open: only creating one, or moving one into another currency, is refused.
        if _changed_into_foreign(doc):
            _refuse(doc)
        return
    if _settles_listed_invoices(doc) and not (doc.doctype in INVOICES and not doc.get("is_return")):
        return
    _refuse(doc)


def before_cancel(doc, method=None) -> None:
    """Cancelling a foreign-currency record is a change too: only inside the window."""
    if not _off() or doc.doctype in ("Account", "Customer", "Supplier") or not _foreign(doc):
        return
    if _settles_listed_invoices(doc):
        return
    _refuse(doc)
