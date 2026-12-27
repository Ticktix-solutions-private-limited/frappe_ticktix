"""Set-up for the Work Site builds (WP7 §4.4, §5.3, §3.5). Idempotent; run from after_migrate
and from the plan-change handler. Returns at once when Helpdesk or HRMS is absent."""

from __future__ import annotations

import os

import frappe

from frappe_ticktix.plugins.work_site import has_feature, installed, system_write

TEMPLATE = "Default"
ON_DUTY = "Ticktix On Duty"
ASSET_FILTER = "Ticktix Work Site Asset Filter"
OUR_ROWS = ("work_site", "asset", "about_employee")


def _rows_wanted() -> dict[str, dict]:
    from frappe_ticktix.plugins.work_site.on_duty import staff_panel_allowed

    base = "frappe_ticktix.plugins.work_site"
    rows = {"work_site": {"visible_to": "Everyone", "url_method": f"{base}.ticket.work_site_options"}}
    if has_feature("asset.register"):
        rows["asset"] = {"visible_to": "Everyone", "url_method": f"{base}.ticket.asset_options"}
    if staff_panel_allowed():
        rows["about_employee"] = {"visible_to": "Agents", "url_method": f"{base}.on_duty.employee_options"}
    return rows


def ensure_ticket_fields() -> None:
    from frappe_ticktix.custom.custom_field.hd_ticket import create_custom_fields

    create_custom_fields()


def ensure_template_rows() -> None:
    """Add our rows to the Default template, remove ours whose key is off; never touch others."""
    if not installed("helpdesk") or not frappe.db.exists("HD Ticket Template", TEMPLATE):
        return
    doc = frappe.get_doc("HD Ticket Template", TEMPLATE)
    wanted = _rows_wanted()
    have = {row.fieldname: row for row in doc.fields}
    changed = False
    for fieldname in OUR_ROWS:
        if fieldname in wanted and fieldname not in have:
            doc.append("fields", {"fieldname": fieldname, "required": 0, "editable_after_creation": 0, **wanted[fieldname]})
            changed = True
        elif fieldname not in wanted and fieldname in have:
            doc.remove(have[fieldname])
            changed = True
    if not changed:
        return
    # keep ours right after customer
    ours = [r for r in doc.fields if r.fieldname in OUR_ROWS]
    rest = [r for r in doc.fields if r.fieldname not in OUR_ROWS]
    at = next((i + 1 for i, r in enumerate(rest) if r.fieldname == "customer"), len(rest))
    doc.fields = rest[:at] + ours + rest[at:]
    for i, row in enumerate(doc.fields, 1):
        row.idx = i
    previous = frappe.flags.in_patch
    frappe.flags.in_patch = True
    try:
        with system_write():
            doc.save(ignore_permissions=True)
    finally:
        frappe.flags.in_patch = previous


def _script(path: str) -> str:
    with open(os.path.join(frappe.get_app_path("frappe_ticktix"), "public", "js", "hd_form_scripts", path), encoding="utf-8") as f:
        return f.read()


def set_form_script(name: str, enabled: bool) -> None:
    if not installed("helpdesk"):
        return
    spec = {
        ON_DUTY: {"file": "on_duty.js", "apply_on_new_page": 0},
        ASSET_FILTER: {"file": "work_site_asset_filter.js", "apply_on_new_page": 1},
    }[name]
    values = {"dt": "HD Ticket", "apply_to": "Form", "apply_to_customer_portal": 0, "is_standard": 1,
              "apply_on_new_page": spec["apply_on_new_page"], "enabled": int(bool(enabled)), "script": _script(spec["file"])}
    have = frappe.db.get_value("HD Form Script", name, list(values), as_dict=True)
    if not have:
        with system_write():  # ours: WP2 refuses client edits of these records
            frappe.get_doc({"doctype": "HD Form Script", "name": name, **values}).insert(ignore_permissions=True)
    elif have != values:
        # Not doc.save(): when a standard script is switched on or off, Helpdesk treats it as one
        # of its own field dependency scripts and fails. It reads scripts straight from the table.
        frappe.db.set_value("HD Form Script", name, values)


def ensure_all() -> None:
    from frappe_ticktix.plugins.work_site.on_duty import staff_panel_allowed

    if installed("helpdesk"):
        ensure_ticket_fields()
        ensure_template_rows()
        set_form_script(ON_DUTY, staff_panel_allowed())
        set_form_script(ASSET_FILTER, has_feature("asset.register"))
    from frappe_ticktix.custom.custom_field import asset, contract

    asset.create_custom_fields()
    contract.create_custom_fields()
