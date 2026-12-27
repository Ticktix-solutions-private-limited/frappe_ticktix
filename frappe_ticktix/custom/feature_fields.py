"""
Fields that belong to a feature key, hidden on a client site whose plan does not include it.

WP0 §8.1. The request and write guards already stop a value being saved into these fields.
This adds the other half: the fields are hidden on the form, and the sensitive ones
(``crm.lending_fields``: loan, KYC and employment details, D18) are also moved to permission
level 9. No DocPerm uses level 9, so Frappe leaves them out of every read (form, REST API,
reports) for every role, and resets them on save. The data stays in the table, so switching
the key back on shows it again.

Runs at the end of every install and migrate (after the fixtures and
``setup_hr_customizations`` have re-created the fields, which resets ``hidden``) and on every
plan change. It is idempotent.
"""

from __future__ import annotations

import frappe

#: no DocPerm on Customer, Contact or Address uses this level (Customer uses 0 and 1)
HIDDEN_PERMLEVEL = 9


def feature_fields() -> dict[str, dict[str, list[str]]]:
    """key -> doctype -> the custom fields that key covers.

    The lending lists are read from the code that creates the fields, so the two never drift.
    """
    from frappe_ticktix.custom.custom_field.address import get_address_custom_fields
    from frappe_ticktix.custom.custom_field.contact import get_contact_custom_fields
    from frappe_ticktix.custom.custom_field.customer import get_customer_custom_fields
    from frappe_ticktix.plugins.entitlements import registry

    def names(defs: dict, doctype: str) -> list[str]:
        return [f["fieldname"] for f in defs[doctype]]

    canteen: dict[str, list[str]] = {}
    for doctype, fieldname in registry.FEATURES_BY_KEY["ops.canteen"].fields:
        canteen.setdefault(doctype, []).append(fieldname)

    return {
        "crm.lending_fields": {
            "Customer": names(get_customer_custom_fields(), "Customer"),
            "Contact": names(get_contact_custom_fields(), "Contact"),
            "Address": names(get_address_custom_fields(), "Address"),
        },
        "ops.canteen": canteen,
    }


def _is_on(key: str) -> bool:
    """On our own ERP, or with the bench switch set, nothing is hidden. Otherwise the plan says.

    Not ``enforcement_suspended()``: that is True during every migrate, and this runs at the
    end of a migrate precisely to put the client's plan back on the fields.
    """
    from frappe_ticktix.plugins.entitlements import checks

    if checks.is_control_plane():
        return True
    try:
        if frappe.get_common_site_config().get(checks.BENCH_DISABLE_KEY):
            return True
    except Exception:
        pass
    return checks.has_feature(key)


def apply_feature_field_visibility() -> dict[str, int]:
    """Hide the fields of every key that is off and show them when it is on. Idempotent.

    Returns how many fields were changed, by key.
    """
    from frappe_ticktix.plugins.entitlements import registry

    changed: dict[str, int] = {}
    for key, by_doctype in feature_fields().items():
        on = _is_on(key)
        sensitive = registry.FEATURES_BY_KEY[key].sensitive
        changed[key] = 0
        for doctype, fieldnames in by_doctype.items():
            touched = False
            for fieldname in fieldnames:
                row = frappe.db.get_value(
                    "Custom Field",
                    {"dt": doctype, "fieldname": fieldname},
                    ["name", "hidden", "permlevel"],
                    as_dict=True,
                )
                if not row:
                    continue
                values = {"hidden": 0 if on else 1}
                if sensitive:
                    values["permlevel"] = 0 if on else HIDDEN_PERMLEVEL
                if all(row.get(k) == v for k, v in values.items()):
                    continue
                # set_value skips the Custom Field controller: only metadata changes, no
                # column change.
                frappe.db.set_value("Custom Field", row.name, values, update_modified=False)
                changed[key] += 1
                touched = True
            if touched:
                frappe.clear_cache(doctype=doctype)
    return changed
