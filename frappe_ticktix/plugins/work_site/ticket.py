"""The ticket fields ``work_site``, ``asset`` and ``about_employee`` (WP7 §4).

Customers have no read on Work Site or Asset, so the option lists read with
``ignore_permissions`` only after working out who is asking.
"""

from __future__ import annotations

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, checks
from frappe_ticktix.plugins.work_site import has_feature

DEAD_ASSET = ("Sold", "Scrapped", "Capitalized", "Cancelled")
LIMIT = 500


def _refuse(key: str) -> None:
    audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype="HD Ticket")
    checks.refuse_feature(key, doctype="HD Ticket")


def is_agent(user: str | None = None) -> bool:
    from helpdesk.utils import is_agent as helpdesk_is_agent

    return bool(helpdesk_is_agent(user))


def customers_of(user: str | None = None) -> tuple[str, ...]:
    from helpdesk.utils import get_customers

    return tuple(get_customers(user or frappe.session.user) or ())


def active_sites(hd_customers: tuple[str, ...] | None = None) -> list[dict]:
    filters: dict = {"active": 1}
    if hd_customers is not None:
        if not hd_customers:
            return []
        filters["hd_customer"] = ("in", hd_customers)
    return frappe.get_all("Work Site", filters=filters, fields=["name", "site_name", "customer", "hd_customer", "location"],
                          order_by="site_name asc", limit=LIMIT)


def _visible_customers() -> tuple[str, ...] | None:
    """None for an agent (every site), the customer's own HD Customers otherwise."""
    if frappe.session.user == "Guest":
        return ()
    if is_agent():
        return None
    return customers_of()


def location_tree(location: str | None) -> tuple[int, int] | None:
    if not location:
        return None
    row = frappe.db.get_value("Location", location, ["lft", "rgt"])
    return tuple(row) if row else None


def asset_at_site(asset_location: str | None, site_location: str | None) -> bool:
    outer, inner = location_tree(site_location), location_tree(asset_location)
    return bool(outer and inner and outer[0] <= inner[0] and inner[1] <= outer[1])


# --------------------------------------------------------------------------------------
# Option lists (url_method of the template rows: called with no arguments)
# --------------------------------------------------------------------------------------


@frappe.whitelist()
def work_site_options() -> list[dict]:
    sites = active_sites(_visible_customers())
    return [{"label": f"{s.site_name} - {s.customer or s.hd_customer}", "value": s.name} for s in sites]


def _assets_in(locations: list[str]) -> list[dict]:
    trees = [t for t in (location_tree(loc) for loc in locations) if t]
    if not trees:
        return []
    Location = frappe.qb.DocType("Location")
    Asset = frappe.qb.DocType("Asset")
    condition = None
    for lft, rgt in trees:
        part = (Location.lft >= lft) & (Location.rgt <= rgt)
        condition = part if condition is None else (condition | part)
    return (
        frappe.qb.from_(Asset)
        .join(Location).on(Location.name == Asset.location)
        .select(Asset.name, Asset.asset_name)
        .where((Asset.docstatus == 1) & Asset.status.notin(DEAD_ASSET) & condition)
        .orderby(Asset.asset_name)
        .limit(LIMIT)
    ).run(as_dict=True)


@frappe.whitelist()
def asset_options() -> list[dict]:
    if not has_feature("asset.register"):
        return []
    sites = active_sites(_visible_customers())
    assets = _assets_in([s.location for s in sites if s.location])
    return [{"label": f"{a.asset_name} ({a.name})", "value": a.name} for a in assets]


@frappe.whitelist()
def assets_at_site(work_site: str) -> list[str]:
    if not has_feature("asset.register"):
        return []
    visible = _visible_customers()
    site = frappe.db.get_value("Work Site", work_site, ["hd_customer", "location"], as_dict=True)
    if not site or (visible is not None and site.hd_customer not in visible):
        raise frappe.PermissionError
    return [a.name for a in _assets_in([site.location] if site.location else [])]


# --------------------------------------------------------------------------------------
# Server rules (doc_events["HD Ticket"]["validate"])
# --------------------------------------------------------------------------------------


def validate_ticket(doc, method=None) -> None:
    if not frappe.get_meta("HD Ticket").has_field("work_site"):
        return
    agent = is_agent()
    _check_work_site(doc, agent)
    _check_asset(doc, agent)
    _check_about_employee(doc, agent)


def _check_work_site(doc, agent: bool) -> None:
    if doc.work_site:
        site = frappe.db.get_value("Work Site", doc.work_site, ["active", "hd_customer"], as_dict=True)
        if not site:
            frappe.throw(_("Please choose the work site for this ticket."))
        if doc.is_new() and not site.active:
            frappe.throw(_("This work site is no longer active."))
        if not doc.customer and agent:
            doc.customer = site.hd_customer
        elif site.hd_customer != doc.customer:
            frappe.throw(_("This work site belongs to another customer."))
        if not agent and site.hd_customer not in customers_of():
            frappe.throw(_("This work site belongs to another customer."))
        return
    if not doc.customer:
        return
    if frappe.db.count("Work Site", {"hd_customer": doc.customer, "active": 1}) <= 1:
        return
    from_email = not doc.get("via_customer_portal") and not agent
    if doc.is_new() and from_email:
        return  # an email cannot choose; an agent fills it later
    if doc.is_new() or (agent and doc.has_value_changed("status")):
        frappe.throw(_("Please choose the work site for this ticket."))


def _check_asset(doc, agent: bool) -> None:
    if not doc.get("asset") or not doc.has_value_changed("asset"):
        return
    if not has_feature("asset.register"):
        _refuse("asset.register")
    row = frappe.db.get_value("Asset", doc.asset, ["docstatus", "status", "location"], as_dict=True)
    if not row or row.docstatus != 1 or row.status in DEAD_ASSET:
        frappe.throw(_("This asset is not in service."))
    if doc.work_site:
        if not asset_at_site(row.location, frappe.db.get_value("Work Site", doc.work_site, "location")):
            frappe.throw(_("This asset is not at the ticket's work site."))
    elif not agent:
        frappe.throw(_("Please choose the work site for this ticket."))


def _check_about_employee(doc, agent: bool) -> None:
    """Only agents tag; a downgrade keeps old tags but refuses any change (TN §6.2a)."""
    if doc.is_new() and not doc.get("about_employee"):
        return
    if not doc.is_new() and not doc.has_value_changed("about_employee"):
        return
    from frappe_ticktix.plugins.work_site.on_duty import staff_panel_allowed

    if not agent:
        raise frappe.PermissionError
    if not staff_panel_allowed():
        _refuse("helpdesk.staff_on_ticket")
