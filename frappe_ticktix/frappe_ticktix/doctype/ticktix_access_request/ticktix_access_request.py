# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""A staff member waiting for the client's approval (WP1 §6.2). Kept 3 years.

Written only by ``frappe_ticktix.plugins.entitlements``; nobody on the client's side can
create, change or delete a row (``access_log.log_has_permission``).
"""

import frappe
from frappe.model.document import Document
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now


class TicktixAccessRequest(Document):
	@staticmethod
	def clear_old_logs(days=1095):
		"""Called by Frappe's log clearing (``default_log_clearing_doctypes``)."""
		table = frappe.qb.DocType("Ticktix Access Request")
		frappe.db.delete(table, filters=(table.requested_at < (Now() - Interval(days=days))))
