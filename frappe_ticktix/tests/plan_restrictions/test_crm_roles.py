"""WP5 CRM Agent and CRM Viewer: L-20 to L-26 (wp5-limit-behaviour.md §6, §11)."""

from __future__ import annotations

import json

import frappe

from frappe_ticktix.patches.v16 import grant_crm_agent_to_crm_users as migration
from frappe_ticktix.plugins.entitlements.meters.counters import crm_seat_users
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.limits import crm_access, crm_roles, handlers
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf


def lead(owner: str | None = None) -> str:
	doc = frappe.get_doc({"doctype": "CRM Lead", "first_name": "Lead", "lead_name": "Lead"})
	doc.insert(ignore_permissions=True)
	if owner:
		frappe.db.set_value("CRM Lead", doc.name, "owner", owner, update_modified=False)
	return doc.name


def open_crm(user: str):
	frappe.set_user(user)
	try:
		crm_access.guard_crm_page(frappe._dict(path="crm"))
	finally:
		frappe.set_user("Administrator")


class TestCrmAccess(lf.TestCase):
	def test_l20_sales_user_alone_cannot_open_or_edit(self):
		clerk = lf.user("l20@example.com", roles=("Sales User",))
		name = lead()
		with helpers.use_plan(lf.plan({"crm": None})), lf.refusals():
			with self.assertRaises(frappe.PermissionError) as e:
				open_crm(clerk)
			self.assertFalse(crm_access.has_crm_permission(frappe.get_doc("CRM Lead", name), "write", clerk))
			self.assertTrue(crm_access.has_crm_permission(frappe.get_doc("CRM Lead", name), "read", clerk))
		self.assertIn("CRM", str(e.exception))

	def test_l21_viewer_opens_reads_never_edits(self):
		viewer = lf.user("l21@example.com", roles=("Sales User",))
		crm_roles.grant_crm_viewer(viewer)
		doc = frappe.get_doc("CRM Lead", lead())
		with helpers.use_plan(lf.plan({"crm": None})):
			open_crm(viewer)
			for ptype in ("create", "write", "delete"):
				self.assertFalse(crm_access.has_crm_permission(doc, ptype, viewer), ptype)
			for ptype in ("read", "report", "export"):
				self.assertTrue(crm_access.has_crm_permission(doc, ptype, viewer), ptype)

	def test_l22_system_manager_without_seat_is_read_only(self):
		admin = lf.user("l22@example.com", roles=("System Manager",))
		doc = frappe.get_doc("CRM Lead", lead())
		with helpers.use_plan(lf.plan({"crm": None})):
			open_crm(admin)
			self.assertTrue(crm_access.can_open_crm(admin))
			self.assertFalse(crm_access.has_crm_permission(doc, "write", admin))

	def test_l23_crm_agent_creates_and_edits_module_unblocked(self):
		email = lf.user("l23@example.com")
		user = frappe.get_doc("User", email)
		user.append("block_modules", {"module": "FCRM"})
		user.save(ignore_permissions=True)
		with helpers.use_plan(lf.plan({"crm": None})):
			crm_roles.grant_crm_agent(email)
			doc = frappe.get_doc("CRM Lead", lead())
			for ptype in ("create", "write", "delete"):
				self.assertTrue(crm_access.has_crm_permission(doc, ptype, email))
			open_crm(email)
		self.assertFalse(any(r.module == "FCRM" for r in frappe.get_doc("User", email).block_modules))

	def test_l24_inbound_leads_need_no_crm_agent(self):
		"""Web forms and email insert with ignore_permissions, so the hook is not asked."""
		with helpers.use_plan(lf.plan({"crm": 0})):
			frappe.set_user("Guest")
			try:
				doc = frappe.get_doc({"doctype": "CRM Lead", "first_name": "Web", "lead_name": "Web"})
				doc.insert(ignore_permissions=True)
			finally:
				frappe.set_user("Administrator")
		self.assertTrue(frappe.db.exists("CRM Lead", doc.name))

	def test_l25_migration_grants_active_sales_users(self):
		active = [lf.user(f"l25-{i}@example.com", roles=("Sales User",)) for i in range(3)]
		idle = lf.user("l25-idle@example.com", roles=("Sales User",))
		for email in active:
			lead(owner=email)
		found = migration.candidates()
		for email in active:
			self.assertIn(email, found)
		self.assertNotIn(idle, found)

		frappe.db.delete("Ticktix Plan Change", {"kind": "crm_agent_migration"})
		sent = []
		with lf.no_commit(), \
			__import__("unittest").mock.patch.object(migration, "send_e13", side_effect=sent.append):
			migration.execute()
		row = frappe.get_all("Ticktix Plan Change", filters={"kind": "crm_agent_migration"}, fields=["details", "n"])[0]
		listed = json.loads(row.details)["users"]
		for email in active:
			self.assertIn("CRM Agent", frappe.get_roles(email))
			self.assertIn(email, listed)
		self.assertNotIn("CRM Agent", frappe.get_roles(idle))
		self.assertEqual(sent, [listed])

		cap = len(crm_seat_users()) - 1
		with helpers.use_plan(lf.plan({"crm": cap})), lf.no_commit():
			done = handlers.reconcile()
		self.assertEqual(done["frozen"].get("crm"), 1)

	def test_l26_billing_clerk_is_not_counted(self):
		before = lf.base("crm")
		lf.user("l26@example.com", roles=("Sales User", "Accounts User"))
		self.assertEqual(lf.base("crm"), before)
		self.assertNotIn("l26@example.com", crm_seat_users())

	def test_e13_is_in_the_catalogue(self):
		from frappe_ticktix.plugins.entitlements import messages

		email = messages.render_email("E13", first_name="Asha", user_list="Ravi, Meena", product="CRM")
		self.assertIn("Ravi, Meena", email["body"])
		self.assertEqual(email["subject"], "Your CRM users are now set up")
