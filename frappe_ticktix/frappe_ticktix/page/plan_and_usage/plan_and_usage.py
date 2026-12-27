"""Plan and Usage (WP6 §7, BR-9). For the client's administrators and Ticktix staff only."""

from __future__ import annotations

from typing import Any

import frappe
from frappe.utils import add_days, nowdate

from frappe_ticktix.plugins.entitlements import checks, messages, registry

HISTORY_KEY = "ticktix:usage_history"
HISTORY_SECONDS = 86400
LOG_PAGE = 50


def _check_access() -> None:
    from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin

    if not (is_company_admin() or checks.is_staff()):
        frappe.throw(messages.text("page_admins_only"), frappe.PermissionError)


@frappe.whitelist()
def get_page_data() -> dict[str, Any]:
    _check_access()
    from frappe_ticktix.plugins.entitlements.api import plan_and_usage

    data = plan_and_usage()
    plan = checks.get_plan()
    data["overrides"] = [
        {**row, "label": messages.feature_label(row["key"]) if row.get("key") in registry.FEATURES_BY_KEY else row.get("key")}
        for row in plan.overrides
    ]
    data["paused"] = frappe.get_all(
        "Ticktix Paused Automation",
        filters={"resumed_at": ("is", "not set")},
        fields=["ref_doctype", "ref_name", "paused_for_state", "paused_at"],
    )
    data["support_access"] = get_support_access()
    data["access_requests"] = _access_requests() if checks.has_feature("platform.staff_approval") else None
    data["plan_changes"] = frappe.get_all(
        "Ticktix Plan Change", fields=["kind", "product", "n", "at", "details", "restored"], order_by="at desc", limit=20
    )
    if not checks.is_staff():
        data.pop("plan_fetched_at", None)
        data.pop("plan_is_stale", None)
    return data


@frappe.whitelist()
def get_support_access(month: str | None = None, start: int = 0) -> list[dict]:
    """The last 90 days of Ticktix support access, newest first (D20, BR-9.4)."""
    _check_access()
    filters: dict[str, Any] = {"at": (">=", add_days(nowdate(), -90))}
    if month:
        filters["at"] = ("between", [f"{month}-01", frappe.utils.get_last_day(f"{month}-01")])
    return frappe.get_all(
        "Ticktix Support Access Log",
        filters=filters,
        fields=["at", "staff_name", "via", "level", "action", "ref_doctype", "ref_name"],
        order_by="at desc",
        start=int(start),
        limit=LOG_PAGE,
    )


def _access_requests() -> dict:
    fields = ["name", "staff_name", "reason", "status", "requested_at", "answered_at", "answered_by"]
    return {
        "waiting": frappe.get_all("Ticktix Access Request", filters={"status": "Waiting"}, fields=fields),
        "answered": frappe.get_all("Ticktix Access Request", filters={"status": ("!=", "Waiting")}, fields=fields,
                                   order_by="requested_at desc", limit=50),
    }


@frappe.whitelist()
def get_usage_history(refresh: int = 0) -> dict:
    """Invoiced figures from our ERP, cached a day; only staff may force a refresh (§7.3)."""
    _check_access()
    from frappe_ticktix.plugins.entitlements.client import post_signed

    cached = frappe.cache.get_value(HISTORY_KEY)
    if cached is not None and not (int(refresh) and checks.is_staff()):
        return cached
    try:
        data = post_signed("get_usage_history", {"schema_version": 1, "months": 12})
    except Exception:
        if cached is not None:
            return {**cached, "stale": 1}
        return {"unavailable": 1, "message": messages.text("history_unavailable")}
    frappe.cache.set_value(HISTORY_KEY, data, expires_in_sec=HISTORY_SECONDS)
    return data
