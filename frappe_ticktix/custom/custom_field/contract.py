"""Custom field on Contract: a contract for one site (WP7 §6.3)."""


def get_contract_custom_fields():
    return {
        "Contract": [
            {"fieldname": "ticktix_work_site", "fieldtype": "Link", "options": "Work Site", "label": "Work Site",
             "insert_after": "party_name", "allow_on_submit": 1},
        ]
    }


def create_custom_fields():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    if not frappe.db.exists("DocType", "Contract"):
        return
    create_custom_fields(get_contract_custom_fields(), update=True)
