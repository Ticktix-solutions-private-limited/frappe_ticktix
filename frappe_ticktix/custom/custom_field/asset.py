"""Custom fields on Asset for assets at a client site (WP7 §6.3). The §6.2 alert fields other
than the AMC pair are phase 2 (D64)."""


def get_asset_custom_fields():
    return {
        "Asset": [
            {"fieldname": "ticktix_work_site", "fieldtype": "Link", "options": "Work Site", "label": "Work Site",
             "insert_after": "location", "read_only": 1, "in_list_view": 1, "in_standard_filter": 1},
            {"fieldname": "ticktix_amc_contract", "fieldtype": "Link", "options": "Contract", "label": "AMC Contract",
             "insert_after": "insurance_end_date",
             "link_filters": '[["Contract","docstatus","=",1],["Contract","party_type","=","Customer"]]'},
            {"fieldname": "ticktix_amc_expiry_date", "fieldtype": "Date", "label": "AMC Expiry Date",
             "insert_after": "ticktix_amc_contract"},
        ]
    }


def create_custom_fields():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    if not frappe.db.exists("DocType", "Asset"):
        return
    create_custom_fields(get_asset_custom_fields(), update=True)
