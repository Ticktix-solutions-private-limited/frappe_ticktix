"""
The one cap check every product uses (WP5 §2), and the handlers that call it (§3).

A free plan is free because it is capped: 10 employees, 25 assets, 2 agents, 2 CRM users
(BR-4.1). An Enterprise client may also have a hard ceiling per company (D34). Both come to
the site as numbers; nothing here reads a plan name.

Ticktix staff are **not** exempt: the cap is the client's plan, and ops raises it with an
override in our ERP. Our own freeze and unfreeze code sets ``frappe.flags.ticktix_limits_system``.
"""

from __future__ import annotations

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, checks, messages, registry

#: product: (meter key, the word in M3, M3a and M4)
PRODUCTS: dict[str, tuple[str, str]] = {
    "hr": ("hr.employees", "employees"),
    "asset": ("asset.count", "assets"),
    "helpdesk": ("helpdesk.agents", "agents"),
    "crm": ("crm.users", "CRM users"),
}

EMPLOYEE_COUNTS = ("Active", "Suspended")
ASSET_GONE = ("Sold", "Scrapped", "Capitalized", "Cancelled")
AGENT_ROLES = ("Agent", "Agent Manager")
CRM_AGENT = "CRM Agent"


class PlanRefusal(frappe.ValidationError):
    """A cap, the storage ceiling or a frozen record refused the action."""


def refuse(key: str, message_key: str, *, kind: str = audit.REFUSAL_LIMIT, doctype: str | None = None,
           exc=PlanRefusal, **values) -> None:
    """Count the refusal (WP3 sends it in the usage report) and raise with the client's message."""
    audit.record_refusal(kind, key, doctype=doctype)
    frappe.throw(messages.render(message_key, **values), exc, title=messages.title(message_key))


def standing_down() -> bool:
    """Our own freeze code, install, migrate, patch, set-up, a test that has not opted in, or
    our ERP itself (``checks.enforcement_suspended``)."""
    return bool(frappe.flags.ticktix_limits_system) or checks.enforcement_suspended()


def cap_for(product_code: str, company: str | None = None) -> int | None:
    """The hard ceiling that applies now, or None (§2.2).

    1. a hard limit on the meter (for the company first, D34);
    2. else the product's hard cap (the Free caps);
    3. else None.
    """
    meter = PRODUCTS[product_code][0]
    limit = checks.get_limit(meter, company=company)
    if limit and limit.get("behaviour") == "hard" and limit.get("value") is not None:
        return int(limit["value"])
    cap = checks.product_plan(product_code).get("hard_cap")
    return int(cap) if cap is not None else None


def check_cap(product_code: str, company: str | None = None, adding: int = 1, *, doctype: str | None = None) -> None:
    """Raise PlanRefusal when the count now plus ``adding`` would pass the cap."""
    if standing_down():
        return
    cap = cap_for(product_code, company)
    if cap is None:
        return
    meter, units = PRODUCTS[product_code]
    from frappe_ticktix.plugins.entitlements import cache

    cache.clear(f"usage:{meter}:")  # count again: an earlier save in this request may have added one
    used = checks.current_usage(meter, company=company)
    if used + adding <= cap:
        return
    from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin

    product = registry.PRODUCTS_BY_CODE.get(product_code)
    if is_company_admin():
        code = messages.cap_code(messages.is_free(checks.product_plan(product_code)))
        refuse(meter, code, doctype=doctype, product=_(product.label) if product else "", cap=cap, units=_(units))
    refuse(meter, "M4", doctype=doctype, units=_(units))


# --------------------------------------------------------------------------------------
# Employee (§3.1)
# --------------------------------------------------------------------------------------


def employee_before_insert(doc, method=None) -> None:
    if doc.status in EMPLOYEE_COUNTS:
        check_cap("hr", doc.company, doctype=doc.doctype)


def employee_validate(doc, method=None) -> None:
    if doc.is_new():
        return
    before = doc.get_doc_before_save()
    if not before:
        return
    counts_now = doc.status in EMPLOYEE_COUNTS
    reactivating = counts_now and before.status not in EMPLOYEE_COUNTS
    moving = counts_now and before.status in EMPLOYEE_COUNTS and doc.company != before.company
    if reactivating or moving:
        check_cap("hr", doc.company, doctype=doc.doctype)
        if doc.get("ticktix_plan_frozen"):
            doc.ticktix_plan_frozen = 0
            doc.ticktix_frozen_from_status = None


# --------------------------------------------------------------------------------------
# Asset (§3.2)
# --------------------------------------------------------------------------------------


def asset_before_insert(doc, method=None) -> None:
    check_cap("asset", doc.company, doctype=doc.doctype)


def asset_validate(doc, method=None) -> None:
    if doc.is_new():
        return
    before = doc.get_doc_before_save()
    if before and before.status in ASSET_GONE and doc.status not in ASSET_GONE:
        check_cap("asset", doc.company, doctype=doc.doctype)


# --------------------------------------------------------------------------------------
# Helpdesk agents (§3.3)
# --------------------------------------------------------------------------------------


def _is_agent(user: str) -> bool:
    try:
        from helpdesk.utils import is_agent

        return bool(is_agent(user))
    except Exception:
        return bool(frappe.db.exists("HD Agent", {"user": user, "is_active": 1}))


def hd_agent_before_insert(doc, method=None) -> None:
    # The User save that Helpdesk's set_user_roles makes must not count this person twice.
    frappe.flags.ticktix_hd_agent_inserting = doc.user
    if doc.is_active and not _counted_as_agent(doc.user):
        check_cap("helpdesk", doctype=doc.doctype)


def _counted_as_agent(user: str) -> bool:
    """Counted already: an active HD Agent, or the role with no HD Agent record (``is_agent``)."""
    if frappe.db.exists("HD Agent", {"user": user, "is_active": 1}):
        return True
    if frappe.db.exists("HD Agent", {"user": user}):
        return False
    enabled = frappe.db.get_value("User", user, "enabled")
    return bool(enabled) and bool(set(frappe.get_roles(user)) & set(AGENT_ROLES))


def hd_agent_validate(doc, method=None) -> None:
    if doc.is_new():
        return
    before = doc.get_doc_before_save()
    if before and not before.is_active and doc.is_active:
        check_cap("helpdesk", doctype=doc.doctype)
        if doc.get("ticktix_plan_frozen"):
            doc.ticktix_plan_frozen = 0


# --------------------------------------------------------------------------------------
# User: seat roles and enabled (§3.4)
# --------------------------------------------------------------------------------------


def user_validate(doc, method=None) -> None:
    if doc.name in ("Administrator", "Guest") or checks.is_staff(doc.name):
        return
    before = doc.get_doc_before_save()
    old_roles = {row.role for row in before.roles} if before else set()
    old_enabled = bool(before.enabled) if before else False
    new_roles = {row.role for row in doc.roles}
    if not doc.enabled:
        return

    def gains(roles) -> bool:
        has_now = bool(new_roles & set(roles))
        had = bool(old_roles & set(roles)) and old_enabled
        return has_now and not had

    if gains((CRM_AGENT,)):
        check_cap("crm", doctype="User")
        if doc.get("ticktix_crm_frozen"):
            doc.ticktix_crm_frozen = 0

    if (
        gains(AGENT_ROLES)
        and frappe.flags.get("ticktix_hd_agent_inserting") != doc.name
        and frappe.db.exists("DocType", "HD Agent")
        and not frappe.db.exists("HD Agent", {"user": doc.name})
    ):
        check_cap("helpdesk", doctype="User")
