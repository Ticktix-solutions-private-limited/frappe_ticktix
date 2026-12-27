# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""One meter's reading on one day.

Written only by the daily snapshot job. Read-only to everyone on the site, including a
System Manager, because these are the figures the invoice is built from and the client is
entitled to see them but not to edit them (BRL-12).

The authoritative copy lives on our ERP as ``Ticktix Usage Reading``, keyed on site, date,
meter and company, so a re-send overwrites rather than double-counts. Our ERP also flags a
site whose readings stop arriving, which is what makes a missing day visible (alert A3).
"""

import frappe
from frappe.model.document import Document
from frappe.utils import add_days, nowdate


class TicktixUsageSnapshot(Document):
    @staticmethod
    def clear_old_logs(days=761):
        """Kept 25 months (WP3 §2.1). Frappe's log clearing calls this daily."""
        frappe.db.delete("Ticktix Usage Snapshot", {"reading_date": ("<", add_days(nowdate(), -int(days)))})


def on_doctype_update():
    """One reading per day, meter and company, so a re-run overwrites (WP3 §2.1).

    Rows written twice before the index existed are folded first, keeping the newest.
    """
    frappe.db.sql(
        """
        delete older from `tabTicktix Usage Snapshot` older
        join `tabTicktix Usage Snapshot` newer
          on newer.reading_date = older.reading_date
         and newer.meter_key = older.meter_key
         and ifnull(newer.company, '') = ifnull(older.company, '')
         and (newer.modified > older.modified
              or (newer.modified = older.modified and newer.name > older.name))
        """
    )
    frappe.db.sql("update `tabTicktix Usage Snapshot` set company = '' where company is null")
    frappe.db.add_unique(
        "Ticktix Usage Snapshot",
        ["reading_date", "meter_key", "company"],
        constraint_name="uniq_tus_date_key_company",
    )
    frappe.db.add_index("Ticktix Usage Snapshot", ["meter_key", "reading_date"])
