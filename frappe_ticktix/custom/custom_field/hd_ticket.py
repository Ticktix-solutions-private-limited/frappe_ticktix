"""Custom fields on HD Ticket (WP7 §4.1). Names fixed by technical notes §4.9; never reqd."""


def get_hd_ticket_custom_fields():
    return {
        "HD Ticket": [
            {"fieldname": "work_site", "fieldtype": "Link", "options": "Work Site", "label": "Work Site",
             "insert_after": "customer", "permlevel": 7, "in_standard_filter": 1, "search_index": 1},
            {"fieldname": "asset", "fieldtype": "Link", "options": "Asset", "label": "Asset",
             "insert_after": "work_site", "permlevel": 7},
            {"fieldname": "about_employee", "fieldtype": "Link", "options": "Employee", "label": "Complaint about",
             "insert_after": "asset", "permlevel": 8, "ignore_user_permissions": 1},
            {"fieldname": "ticktix_contact_mobile", "fieldtype": "Data", "label": "Contact Mobile",
             "insert_after": "about_employee", "permlevel": 8, "read_only": 1, "hidden": 1,
             "fetch_from": "contact.mobile_no"},
        ]
    }


def create_custom_fields():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    if not frappe.db.exists("DocType", "HD Ticket"):
        return
    create_custom_fields(get_hd_ticket_custom_fields(), update=True)
