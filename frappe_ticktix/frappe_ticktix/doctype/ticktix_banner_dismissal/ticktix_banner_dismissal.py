# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""A banner a user dismissed (WP6 §2.1). A changed banner has a new fingerprint and shows again. Kept 12 months.

Written only by ``frappe_ticktix.plugins.lifecycle``; nobody on the client's side can create,
change or delete a row.
"""

import frappe
from frappe.model.document import Document
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now


class TicktixBannerDismissal(Document):
	@staticmethod
	def clear_old_logs(days=365):
		"""Called by Frappe's log clearing (``default_log_clearing_doctypes``)."""
		table = frappe.qb.DocType("Ticktix Banner Dismissal")
		frappe.db.delete(table, filters=(table.dismissed_at < (Now() - Interval(days=days))))


def on_doctype_update():
	frappe.db.add_unique("Ticktix Banner Dismissal", ["user", "banner", "fingerprint"], constraint_name="unique_dismissal")
