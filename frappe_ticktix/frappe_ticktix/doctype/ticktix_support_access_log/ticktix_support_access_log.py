# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""A row for every staff sign-in and every change staff made (WP1 §6.1). Kept 3 years.

Written only by ``frappe_ticktix.plugins.entitlements``; nobody on the client's side can
create, change or delete a row (``access_log.log_has_permission``).
"""

import frappe
from frappe.model.document import Document
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now


class TicktixSupportAccessLog(Document):
	@staticmethod
	def clear_old_logs(days=1095):
		"""Called by Frappe's log clearing (``default_log_clearing_doctypes``)."""
		table = frappe.qb.DocType("Ticktix Support Access Log")
		frappe.db.delete(table, filters=(table.at < (Now() - Interval(days=days))))
