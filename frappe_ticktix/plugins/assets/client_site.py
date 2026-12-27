"""Assets at a client site under a contract (WP7 §6.3, ``asset.client_site``)."""

from __future__ import annotations

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, checks

KEY = "asset.client_site"


def _has_fields() -> bool:
    return frappe.get_meta("Asset").has_field("ticktix_work_site")


def work_site_for(location: str | None) -> str | None:
    """Walk up from the asset's Location to the first one a Work Site owns."""
    seen = set()
    while location and location not in seen:
        seen.add(location)
        site = frappe.db.get_value("Work Site", {"location": location})
        if site:
            return site
        location = frappe.db.get_value("Location", location, "parent_location")
    return None


def set_work_site(doc, method=None) -> None:
    """``before_validate``: derived on every plan, it costs nothing and keeps tickets honest."""
    if not _has_fields():
        return
    doc.ticktix_work_site = work_site_for(doc.location)
    if doc.ticktix_work_site and not doc.ticktix_amc_contract and doc.is_new() and checks.has_feature(KEY):
        doc.ticktix_amc_contract = frappe.db.get_value("Work Site", doc.ticktix_work_site, "contract")


def validate_asset(doc, method=None) -> None:
    if not _has_fields() or not doc.ticktix_amc_contract:
        return
    if doc.has_value_changed("ticktix_amc_contract") and not checks.has_feature(KEY):
        audit.record_refusal(audit.REFUSAL_FEATURE, KEY, doctype="Asset")
        checks.refuse_feature(KEY, doctype="Asset")
    contract = frappe.db.get_value("Contract", doc.ticktix_amc_contract, ["party_name", "end_date"], as_dict=True)
    customer = frappe.db.get_value("Work Site", doc.ticktix_work_site, "customer") if doc.ticktix_work_site else None
    if not contract or contract.party_name != customer:
        frappe.throw(_("The contract must be with the customer of the asset's work site."))
    doc.ticktix_amc_expiry_date = contract.end_date


def contract_changed(doc, method=None) -> None:
    """Keep the AMC date of every linked asset in step; no save, so no version noise."""
    if not frappe.db.exists("DocType", "Asset") or not _has_fields():
        return
    for name in frappe.get_all("Asset", filters={"ticktix_amc_contract": doc.name}, pluck="name"):
        frappe.db.set_value("Asset", name, "ticktix_amc_expiry_date", doc.end_date, update_modified=False)
