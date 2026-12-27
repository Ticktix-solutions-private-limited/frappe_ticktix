# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""Which records the administrator chose to keep active when a cap applies (WP5 §9.2, D13, banner B7).

Written only by ``frappe_ticktix.plugins.limits``; nobody on the client's side can create,
change or delete a row (``access_log.log_has_permission``).
"""

import frappe
from frappe.model.document import Document


class TicktixActiveChoice(Document):
	pass
