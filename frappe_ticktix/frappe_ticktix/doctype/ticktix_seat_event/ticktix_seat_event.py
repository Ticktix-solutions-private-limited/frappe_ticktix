# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""The moment a seat was switched on or off.

Helpdesk agents and CRM users are billed on the highest number active **at the same moment**
in the month, not on a daily reading, so that replacing one person with another mid-month
costs the client nothing (D5, D4). That peak can only be worked out from the activations and
deactivations themselves, which is what these rows are.

Written by :mod:`frappe_ticktix.plugins.entitlements.meters.seats`, which compares each user's
seat with the last event and writes only a change (WP3 §6). No client reads these.
"""

import frappe
from frappe.model.document import Document
from frappe.utils import add_days, now_datetime


class TicktixSeatEvent(Document):
    @staticmethod
    def clear_old_logs(days=761):
        """Kept 25 months. The monthly Baseline rows make older ones unnecessary (WP3 §6.4)."""
        frappe.db.delete("Ticktix Seat Event", {"occurred_at": ("<", add_days(now_datetime(), -int(days)))})


def on_doctype_update():
    frappe.db.add_index("Ticktix Seat Event", ["meter_key", "occurred_at"])
    frappe.db.add_index("Ticktix Seat Event", ["meter_key", "subject", "occurred_at"])
