"""Seat events: the old lower-case actions become the WP3 names (WP3 §2.2)."""

import frappe


def execute():
	if not frappe.db.table_exists("Ticktix Seat Event"):
		return
	frappe.db.sql("update `tabTicktix Seat Event` set action = 'Activate' where action = 'activated'")
	frappe.db.sql("update `tabTicktix Seat Event` set action = 'Deactivate' where action = 'deactivated'")
