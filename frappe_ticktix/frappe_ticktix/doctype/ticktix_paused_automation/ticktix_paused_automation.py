# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""An automation switched off while the account is read-only or paused (WP6 §2.2, D28), so that resuming switches back on only what was switched off.

Written only by ``frappe_ticktix.plugins.lifecycle``; nobody on the client's side can create,
change or delete a row.
"""

import frappe
from frappe.model.document import Document


class TicktixPausedAutomation(Document):
	pass
