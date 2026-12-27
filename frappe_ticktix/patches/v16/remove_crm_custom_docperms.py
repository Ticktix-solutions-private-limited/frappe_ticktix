"""Take out the Custom DocPerm rows WP1 added for CRM Agent and CRM Viewer (WP5 §6.3).

One Custom DocPerm row for a doctype makes Frappe ignore that doctype's standard permissions.
Our rows are removed; if what is left is only the copy Frappe made of the standard rules, the
doctype goes back to its standard permissions entirely. A client's own changes are kept.
"""

import frappe

DOCTYPES = ("CRM Lead", "CRM Deal", "CRM Organization", "CRM Task", "CRM Note", "FCRM Note")
ROLES = ("CRM Agent", "CRM Viewer")
RIGHTS = ("read", "write", "create", "delete", "submit", "cancel", "amend", "report", "export",
          "import", "share", "print", "email", "if_owner", "select")


def _rows(table: str, doctype: str) -> set[tuple]:
    rows = frappe.get_all(table, filters={"parent": doctype}, fields=["role", "permlevel", *RIGHTS])
    return {tuple(row.get(k) or 0 for k in ("role", "permlevel", *RIGHTS)) for row in rows}


def execute():
    for doctype in DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            continue
        if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": ("in", ROLES)}):
            continue
        frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": ("in", ROLES)})
        if _rows("Custom DocPerm", doctype) <= _rows("DocPerm", doctype):
            frappe.db.delete("Custom DocPerm", {"parent": doctype})
        frappe.clear_cache(doctype=doctype)
