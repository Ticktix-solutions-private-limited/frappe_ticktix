"""
What WP5 needs on a site (§6.1, §7.4). Idempotent; runs after install and every migrate.

The CRM roles get no Custom DocPerm rows: one such row for a doctype makes Frappe ignore that
doctype's standard permissions, which would break CRM's own set-up (§6.3). The edit rule is
the ``has_permission`` hook in ``crm_access`` instead.
"""

from __future__ import annotations

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

ROLES = ("CRM Agent", "CRM Viewer")


def _marker(fieldname, label, fieldtype="Check", insert_after=None, **kw) -> dict:
    df = {
        "fieldname": fieldname,
        "label": label,
        "fieldtype": fieldtype,
        "hidden": 1,
        "read_only": 1,
        "no_copy": 1,
        "translatable": 0,
        **kw,
    }
    if fieldtype == "Check":
        df["default"] = "0"
    if insert_after:
        df["insert_after"] = insert_after
    return df


def custom_fields() -> dict[str, list[dict]]:
    return {
        "Asset": [
            {
                "fieldname": "ticktix_plan_frozen",
                "label": "Read-only on current plan",
                "fieldtype": "Check",
                "default": "0",
                "insert_after": "status",
                "read_only": 1,
                "allow_on_submit": 1,
                "no_copy": 1,
                "in_standard_filter": 1,
                "translatable": 0,
            }
        ],
        "Employee": [
            # visible as a list filter, so HR can see who was frozen (§7.4)
            _marker("ticktix_plan_frozen", "Read-only on current plan", insert_after="status",
                    hidden=0, in_standard_filter=1),
            _marker("ticktix_frozen_from_status", "Status before freeze", "Data",
                    insert_after="ticktix_plan_frozen"),
        ],
        "HD Agent": [_marker("ticktix_plan_frozen", "Switched off by plan", insert_after="is_active")],
        "User": [_marker("ticktix_crm_frozen", "CRM seat removed by plan", insert_after="ticktix_company_admin")],
    }


def make_custom_fields() -> None:
    fields = {dt: dfs for dt, dfs in custom_fields().items() if frappe.db.exists("DocType", dt)}
    create_custom_fields(fields, update=True)


def make_roles() -> int:
    made = 0
    for role in ROLES:
        if frappe.db.exists("Role", role):
            continue
        frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1, "is_custom": 1}).insert(
            ignore_permissions=True
        )
        made += 1
    return made


def after_install() -> None:
    after_migrate()


def after_migrate() -> None:
    make_roles()
    make_custom_fields()
