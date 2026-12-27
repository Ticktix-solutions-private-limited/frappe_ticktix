"""
Gates on some records of a doctype, not all of it (WP2 §3.1, §5.11, §5.12).

Three things a whole-doctype gate cannot say:

* **Record rules.** One Frappe doctype holds records of several products. An Assignment Rule
  on ``HD Ticket`` is Helpdesk's, one on ``CRM Lead`` is CRM's, the rest are Build. Placed in
  the registry as ``records=("Assignment Rule[document_type=HD Ticket]",)``.
* **Supporting records** (``SUPPORT``). A product that is not the doctype's owner still needs
  some of its records: an Assets-only client picks a fixed-asset Item and a Customer, and
  reads the Journal Entries depreciation posts (navigation doc §4).
* **Our own records** (``SYSTEM_OWNED``). Our fields and scripts are part of our products, not
  client customisation: readable and running on every plan, edited only by Ticktix.

Read by ``guards.docs`` (permission, list and write layers) and ``guards.request`` (opening a
list or form). Everything here is a refusal or a narrower list; nothing grants a role.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import checks, registry

WRITE_PTYPES = frozenset({"create", "write", "submit", "cancel", "amend", "delete", "import"})

#: ptypes a "select" supporting record allows: picking it in a link field
SELECT_PTYPES = frozenset({"select"})


# --------------------------------------------------------------------------------------
# Grammar
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordRule:
    keys: tuple[str, ...]
    doctype: str
    filters: tuple[tuple[str, str, Any], ...]
    #: ``"Doctype!write"``: reading stays with the doctype's own key
    write_only: bool = False

    def matches(self, doc) -> bool:
        return all(_compare(doc.get(field), op, value) for field, op, value in self.filters)

    def sql(self) -> str:
        """The rule as a SQL condition on the doctype's table."""
        table = f"`tab{self.doctype}`"
        parts = []
        for field, op, value in self.filters:
            column = f"{table}.`{field}`"
            if op in ("in", "not in"):
                values = ", ".join(frappe.db.escape(str(v)) for v in value)
                parts.append(f"ifnull({column}, '') {op} ({values})")
            else:
                parts.append(f"ifnull({column}, '') {op} {frappe.db.escape(str(value))}")
        return " and ".join(parts) or "1=1"


_ENTRY = re.compile(r"^(?P<doctype>[^\[]+)\[(?P<filters>.+)\]$")
_FILTER = re.compile(r"^\s*(?P<field>[a-z_0-9]+)\s*(?P<op>!=|=| not in | in )\s*(?P<value>.*?)\s*$")


def parse(entry: str, keys: tuple[str, ...]) -> RecordRule:
    """``"Report[report_type=Query Report,is_standard=No]"`` -> a :class:`RecordRule`."""
    if entry.endswith("!write"):
        return RecordRule(keys, entry[: -len("!write")].strip(), (), write_only=True)
    match = _ENTRY.match(entry)
    if not match:
        raise ValueError(f"Not a record rule: {entry!r}")
    filters = []
    for part in match.group("filters").split(","):
        f = _FILTER.match(part)
        if not f:
            raise ValueError(f"Not a record filter: {part!r} in {entry!r}")
        op = f.group("op").strip()
        value: Any = f.group("value")
        if op in ("in", "not in"):
            value = tuple(v.strip() for v in value.split("|"))
        filters.append((f.group("field"), op, value))
    return RecordRule(keys, match.group("doctype").strip(), tuple(filters))


def _compare(actual, op, value) -> bool:
    actual = "" if actual is None else str(actual)
    if op == "=":
        return actual == str(value)
    if op == "!=":
        return actual != str(value)
    if op == "in":
        return actual in value
    if op == "not in":
        return actual not in value
    return False


def _build_rules() -> dict[str, tuple[RecordRule, ...]]:
    rules: dict[str, list[RecordRule]] = {}
    for feature in registry.FEATURES:
        for entry in feature.records:
            rule = parse(entry, (feature.key,))
            rules.setdefault(rule.doctype, []).append(rule)
    return {doctype: tuple(found) for doctype, found in rules.items()}


#: doctype -> the record rules on it
RECORD_RULES: dict[str, tuple[RecordRule, ...]] = _build_rules()


# --------------------------------------------------------------------------------------
# Supporting records (navigation doc §4, WP2 §5.11)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Support:
    #: keys that give full access as well as the doctype's own (an Item is Selling's too)
    primary: tuple[str, ...]
    #: keys that give the supporting access below
    granted_by: tuple[str, ...]
    #: "select": picked in a link field only. "read": opened and listed, never changed.
    #: "limited": the matching records only, which may also be created and changed.
    access: str
    #: SQL condition on the doctype's table for "read" and "limited"; empty for every record
    condition: str = ""


#: The Journal Entries other products post (C-9, answered from erpnext v16): asset
#: depreciation and disposal, payroll, expense claims and advances, full and final.
_JE_REFERENCE = (
    "exists (select 1 from `tabJournal Entry Account` jea where jea.parent = `tabJournal Entry`.name"
    " and jea.reference_type in ('Asset', 'Payroll Entry', 'Expense Claim', 'Employee Advance',"
    " 'Full and Final Statement'))"
)

SUPPORT: dict[str, Support] = {
    "Item": Support(
        ("erp.stock", "erp.selling", "erp.buying", "mfg.core"),
        ("asset.register",),
        "limited",
        "`tabItem`.`is_fixed_asset` = 1",
    ),
    "Item Group": Support(("erp.stock", "erp.selling", "erp.buying", "mfg.core"), ("asset.register",), "select"),
    "UOM": Support(("erp.stock", "erp.selling", "erp.buying", "mfg.core"), ("asset.register",), "select"),
    "Account": Support(("erp.accounts",), ("asset.register", "payroll.core", "hr.expenses"), "select"),
    "Cost Center": Support(("erp.accounts",), ("asset.register", "payroll.core", "hr.expenses"), "select"),
    "Finance Book": Support(("erp.accounts", "erp.finance_books"), ("asset.register", "payroll.core", "hr.expenses"), "select"),
    "Journal Entry": Support(
        ("erp.accounts",),
        ("asset.depreciation", "asset.register", "payroll.core", "hr.expenses"),
        "read",
        f"(`tabJournal Entry`.`voucher_type` in ('Depreciation Entry', 'Asset Disposal') or {_JE_REFERENCE})",
    ),
    "Payment Entry": Support(
        ("erp.accounts",),
        ("hr.expenses",),
        "read",
        "exists (select 1 from `tabPayment Entry Reference` per where per.parent = `tabPayment Entry`.name"
        " and per.reference_doctype in ('Expense Claim', 'Employee Advance'))",
    ),
    "Customer": Support(("erp.selling", "crm.core"), ("asset.client_site", "asset.register", "helpdesk.core"), "select"),
    "Supplier": Support(("erp.buying",), ("asset.register",), "select"),
    "Employee": Support(("hr.core",), ("asset.register", "crm.core", "helpdesk.core"), "select"),
    "Department": Support(("hr.core",), ("asset.register", "crm.core", "helpdesk.core"), "select"),
    "Designation": Support(("hr.core",), ("asset.register", "crm.core", "helpdesk.core"), "select"),
    "Branch": Support(("hr.core",), ("asset.register", "crm.core", "helpdesk.core"), "select"),
    "Holiday List": Support(("hr.core",), ("helpdesk.core",), "select"),
}


def support_for(doctype: str) -> Support | None:
    """The supporting access the plan gives to a doctype whose own keys are off, if any."""
    support = SUPPORT.get(doctype)
    if not support:
        return None
    if any(checks.has_feature(key) for key in support.granted_by):
        return support
    return None


def has_primary(doctype: str) -> bool:
    """True when one of the extra primary keys (an Item is Selling's too) is on."""
    support = SUPPORT.get(doctype)
    return bool(support and any(checks.has_feature(key) for key in support.primary))


def _matches_condition(doc, condition: str) -> bool:
    if not condition:
        return True
    is_new = doc.is_new() if hasattr(doc, "is_new") else not doc.get("creation")
    if is_new or not doc.name:
        # A new record: only a simple column test can be judged before it exists.
        if doc.doctype == "Item":
            return bool(doc.get("is_fixed_asset"))
        return False
    return bool(
        frappe.db.sql(
            f"select name from `tab{doc.doctype}` where name = %s and {condition}",
            doc.name,
        )
    )


# --------------------------------------------------------------------------------------
# Our own records (WP2 §5.12, WP7 §9.3)
# --------------------------------------------------------------------------------------

#: Records of a gated doctype that are ours: by name. Custom Field names are "<dt>-<fieldname>".
SYSTEM_OWNED: dict[str, tuple[str, ...]] = {
    "Custom Field": (
        "Shift Assignment-custom_enable_live_geo_tracking",
        # WP7 §4.1, §3.5, §6.3
        "HD Ticket-work_site",
        "HD Ticket-asset",
        "HD Ticket-about_employee",
        "HD Ticket-ticktix_contact_mobile",
        "Shift Assignment-ticktix_work_site",
        "Asset-ticktix_work_site",
        "Asset-ticktix_amc_contract",
        "Asset-ticktix_amc_expiry_date",
        "Contract-ticktix_work_site",
    ),
    "HD Form Script": ("Ticktix On Duty", "Ticktix Work Site Asset Filter"),
}

#: Any record of these doctypes whose module is ours is ours too (our fixtures carry it).
SYSTEM_OWNED_MODULE = "Frappe Ticktix"
_MODULE_DOCTYPES = frozenset({"Custom Field", "HD Form Script", "Client Script", "Property Setter"})


def system_owned(doc) -> bool:
    names = SYSTEM_OWNED.get(doc.doctype)
    if names and doc.name in names:
        return True
    return doc.doctype in _MODULE_DOCTYPES and doc.get("module") == SYSTEM_OWNED_MODULE


def _system_owned_sql(doctype: str) -> str:
    parts = []
    names = SYSTEM_OWNED.get(doctype)
    if names:
        parts.append(f"`tab{doctype}`.name in ({', '.join(frappe.db.escape(n) for n in names)})")
    if doctype in _MODULE_DOCTYPES and frappe.get_meta(doctype).has_field("module"):
        parts.append(f"`tab{doctype}`.`module` = {frappe.db.escape(SYSTEM_OWNED_MODULE)}")
    return " or ".join(parts)


# --------------------------------------------------------------------------------------
# Decisions
# --------------------------------------------------------------------------------------


def refused_key(doc, ptype: str | None) -> str | None:
    """The key that refuses this document for this permission type, or None.

    For the permission layer (``guards.docs.has_permission``) and the write guard. Our own
    records are always readable and only Ticktix changes them. A record matching a rule whose
    key is off is refused. Assignment Rules are left to their write guard, which saves them
    switched off rather than refusing (W-19).
    """
    if system_owned(doc):
        if ptype in WRITE_PTYPES:
            return "platform.running_the_site"
        return None

    for rule in RECORD_RULES.get(doc.doctype, ()):
        if rule.write_only and ptype not in WRITE_PTYPES:
            continue
        if not rule.matches(doc):
            continue
        if any(checks.has_feature(key) for key in rule.keys):
            continue
        if doc.doctype == "Assignment Rule" and ptype in WRITE_PTYPES:
            continue
        return rule.keys[0]
    return None


def condition(doctype: str) -> str:
    """The list condition for record rules: hide the records whose key is off."""
    rules = RECORD_RULES.get(doctype)
    if not rules:
        return ""
    hidden = [
        rule.sql()
        for rule in rules
        if not rule.write_only and not any(checks.has_feature(k) for k in rule.keys)
    ]
    if not hidden:
        return ""
    cond = " and ".join(f"not ({sql})" for sql in hidden)
    keep = _system_owned_sql(doctype)
    return f"(({cond}) or ({keep}))" if keep else f"({cond})"


def support_condition(doctype: str) -> str | None:
    """The list condition when only supporting access applies; None when it does not."""
    support = support_for(doctype)
    if support is None:
        return None
    return support.condition or ""


def support_allows(doc, ptype: str | None) -> bool:
    """Whether supporting access allows this permission on this document."""
    if doc.doctype == "Asset Repair":
        # Open repairs may be finished for 30 days after asset.repair goes (WP5 §8.3)
        from frappe_ticktix.plugins.limits.downgrade import repair_window_allows

        if repair_window_allows(doc, ptype or "read"):
            return True
    support = support_for(doc.doctype)
    if support is None:
        return False
    ptype = ptype or "read"
    if support.access == "select":
        return ptype in SELECT_PTYPES or ptype == "read"
    if not _matches_condition(doc, support.condition):
        return False
    if support.access == "read":
        return ptype not in WRITE_PTYPES
    return True  # limited: the matching records, read and written


def opening_refused(doctype: str) -> bool:
    """For the request guard: a select-only supporting doctype cannot be opened as a list
    or a form, only picked in a link field."""
    support = support_for(doctype)
    return support is not None and support.access == "select"

