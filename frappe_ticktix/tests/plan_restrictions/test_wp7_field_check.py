"""The WP7 §0 field check patch (D83): hand-made fields like ours are merged or listed."""

from __future__ import annotations

import frappe
from frappe.tests import IntegrationTestCase

from frappe_ticktix.patches.v16 import merge_hand_made_wp7_fields as patch

TICKET = "WP7-CHECK-TICKET"


class TestWp7FieldCheck(IntegrationTestCase):
	def setUp(self):
		if not frappe.db.exists("DocType", "HD Ticket"):
			self.skipTest("Helpdesk not installed")
		patch._ensure_ours("HD Ticket")

	def hand_made(self, fieldname, label, fieldtype, options=None):
		doc = frappe.get_doc({"doctype": "Custom Field", "dt": "HD Ticket", "fieldname": fieldname, "label": label,
		                      "fieldtype": fieldtype, "options": options, "insert_after": "subject"})
		doc.insert(ignore_permissions=True)
		self.addCleanup(self.drop, doc.name)
		return doc

	@staticmethod
	def drop(name):
		# adding the field committed (DDL), so its removal is committed too, or the test's
		# rollback would bring it back
		frappe.delete_doc("Custom Field", name, force=True, ignore_permissions=True)
		frappe.db.delete("HD Ticket", {"name": TICKET})
		frappe.db.commit()

	def ticket(self, **values):
		frappe.db.delete("HD Ticket", {"name": TICKET})
		cols = {"name": TICKET, "subject": "WP7 field check", **values}
		frappe.db.sql(f"insert into `tabHD Ticket` ({', '.join(f'`{k}`' for k in cols)}) "
		              f"values ({', '.join(['%s'] * len(cols))})", list(cols.values()))
		self.addCleanup(lambda: frappe.db.delete("HD Ticket", {"name": TICKET}))

	def test_one_clear_match_is_copied_and_hidden(self):
		field = self.hand_made("custom_ticket_asset", "Asset", "Link", "Asset")
		self.ticket(custom_ticket_asset="WP7-ASSET-1")
		result = patch.check()
		self.assertEqual(frappe.db.get_value("HD Ticket", TICKET, "asset"), "WP7-ASSET-1")
		self.assertEqual(frappe.db.get_value("Custom Field", field.name, "hidden"), 1)
		self.assertTrue(any("custom_ticket_asset -> HD Ticket.asset: 1 values copied" in m for m in result["merged"]))

	def test_our_value_is_never_overwritten(self):
		self.hand_made("custom_ticket_asset", "Asset", "Link", "Asset")
		self.ticket(custom_ticket_asset="WP7-ASSET-OLD", asset="WP7-ASSET-OURS")
		patch.check()
		self.assertEqual(frappe.db.get_value("HD Ticket", TICKET, "asset"), "WP7-ASSET-OURS")

	def test_a_site_linked_elsewhere_is_listed_not_changed(self):
		field = self.hand_made("custom_site", "Site", "Link", "Location")
		result = patch.check()
		self.assertEqual(frappe.db.get_value("Custom Field", field.name, "hidden"), 0)
		self.assertTrue(any(m.startswith("HD Ticket.custom_site (Site, Link to Location)") for m in result["review"]))
		self.assertEqual(result["merged"], [])

	def test_two_matches_copy_nothing(self):
		self.hand_made("custom_asset_one", "Asset", "Link", "Asset")
		self.hand_made("custom_asset_two", "Other asset", "Link", "Asset")
		self.ticket(custom_asset_one="WP7-ASSET-1")
		result = patch.check()
		self.assertFalse(frappe.db.get_value("HD Ticket", TICKET, "asset"))
		self.assertTrue(any("more than one hand-made match" in m for m in result["review"]))

	def test_our_own_fields_are_never_candidates(self):
		result = patch.check()
		for line in result["merged"] + result["review"]:
			self.assertNotIn("ticktix_", line.split(" ")[0])
			self.assertFalse(line.startswith(("HD Ticket.work_site ", "HD Ticket.asset ", "HD Ticket.about_employee ")))
