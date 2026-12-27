"""
Document hooks for the meters (WP3 §11). Thin: each returns at once on the control plane,
during install or migrate and when ``frappe.flags.ticktix_meters_off`` is set, and never lets
an error stop the client's save. Counts are query-based; these only record seat changes,
correct a file's size, and ask for a threshold check.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements.meters import seats


def _off() -> bool:
    return seats._off()


def _enqueue(key: str, company: str | None = None) -> None:
    if _off():
        return
    try:
        from frappe_ticktix.plugins.entitlements.meters import thresholds

        thresholds.enqueue(key, company)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: threshold enqueue failed")


user_changed = seats.user_changed
user_deleted = seats.user_deleted
user_renamed = seats.user_renamed
role_changed = seats.role_changed
agent_changed = seats.agent_changed


def employee_changed(doc, method=None) -> None:
    if method == "on_update" and not doc.has_value_changed("status"):
        return
    _enqueue("hr.employees", doc.get("company"))


def asset_inserted(doc, method=None) -> None:
    """Keep the day's peak (an asset added and scrapped the same day still counts), then
    check the thresholds (§4.4, §10.4)."""
    if _off():
        return
    try:
        from frappe_ticktix.plugins.entitlements.meters import thresholds

        thresholds.record_asset_peak(doc.get("company"))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: asset peak failed")
    _enqueue("asset.count", doc.get("company"))


def file_true_size(doc, method=None) -> None:
    """A new upload's size is its real content length, not the form's ``file_size``, which
    ``File.validate`` copies over the measured one (``file.py`` line 198, §4.10)."""
    content = getattr(doc, "_content", None)
    if doc.is_new() and content is not None:
        doc.file_size = len(content if isinstance(content, bytes) else str(content).encode())


def file_inserted(doc, method=None) -> None:
    _enqueue("platform.storage_gb")
