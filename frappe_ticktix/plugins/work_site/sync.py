"""Keep the standard Shift Location and ERPNext Location in step with a Work Site (WP7 §3.3).

Renaming ``site_name`` renames neither record: ``location_name`` is the document name in both
doctypes, so a change would mean a rename. Both names are left alone; the display name lives in
the Work Site only.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.work_site import has_feature, installed, system_write

GROUP = "Client sites"


def _record_name(ws) -> str:
    return f"{ws.site_name} ({ws.name})"


def sync_shift_location(ws) -> None:
    if not installed("hrms") or not has_feature("hr.client_site_posting"):
        return
    values = {"latitude": ws.latitude, "longitude": ws.longitude, "geolocation": ws.geolocation,
              "checkin_radius": ws.checkin_radius or 0}
    if ws.shift_location and frappe.db.exists("Shift Location", ws.shift_location):
        frappe.db.set_value("Shift Location", ws.shift_location, values)
        return
    doc = frappe.get_doc({"doctype": "Shift Location", "location_name": _record_name(ws), **values})
    with system_write():
        doc.insert(ignore_permissions=True)
    ws.db_set("shift_location", doc.name, update_modified=False)


def _group() -> str:
    if not frappe.db.exists("Location", GROUP):
        with system_write():
            frappe.get_doc({"doctype": "Location", "location_name": GROUP, "is_group": 1}).insert(ignore_permissions=True)
    return GROUP


def sync_location(ws) -> None:
    if not installed("erpnext") or not has_feature("asset.register"):
        return
    values = {"latitude": ws.latitude, "longitude": ws.longitude, "location": ws.geolocation}
    if ws.location and frappe.db.exists("Location", ws.location):
        frappe.db.set_value("Location", ws.location, values)
        return
    doc = frappe.get_doc({"doctype": "Location", "location_name": _record_name(ws), "is_group": 1,
                          "parent_location": _group(), **values})
    with system_write():
        doc.insert(ignore_permissions=True)
    ws.db_set("location", doc.name, update_modified=False)


def sync_all(ws) -> None:
    sync_shift_location(ws)
    sync_location(ws)


def sync_every_site() -> None:
    """When a key turns on later (WP7 §8)."""
    for name in frappe.get_all("Work Site", filters={"active": 1}, pluck="name"):
        sync_all(frappe.get_doc("Work Site", name))


def set_assignment_work_site(doc, method=None) -> None:
    """``Shift Assignment.before_validate``: show the site next to the Shift Location (§3.5)."""
    if not frappe.get_meta("Shift Assignment").has_field("ticktix_work_site"):
        return
    doc.ticktix_work_site = (
        frappe.db.get_value("Work Site", {"shift_location": doc.shift_location}) if doc.shift_location else None
    )
    if doc.is_new() and doc.ticktix_work_site and not frappe.db.get_value("Work Site", doc.ticktix_work_site, "active"):
        frappe.throw(frappe._("This work site is no longer active."))


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def shift_location_query(doctype, txt, searchfield, start, page_len, filters):
    """Shift Assignment's picker (§3.5): Shift Locations of an active Work Site, plus the
    client's own (linked to no Work Site). ``link_filters`` cannot say "linked to none"."""
    inactive = frappe.get_all("Work Site", filters={"active": 0, "shift_location": ("is", "set")}, pluck="shift_location")
    conditions = [["name", "like", f"%{txt}%"]]
    if inactive:
        conditions.append(["name", "not in", inactive])
    return frappe.get_all("Shift Location", filters=conditions, fields=["name"], start=start,
                          page_length=page_len, as_list=True)
