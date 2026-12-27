"""WP5 free hard caps and the storage ceiling: L-1 to L-19 (wp5-limit-behaviour.md §11)."""

from __future__ import annotations

import os
from unittest import mock

import frappe

from frappe_ticktix.plugins.entitlements import checks, messages
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.limits import caps, storage
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf
from frappe_ticktix.tests.plan_restrictions.limits_fixtures import A, B

GB = 1024**3


def new_employee(company=A, status="Active"):
	return frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": "Cap",
			"company": company,
			"status": status,
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2024-01-01",
		}
	)


class TestEmployeeCap(lf.TestCase):
	def test_l1_tenth_saved_eleventh_refused_m3_m4(self):
		cap = lf.base("hr") + 1
		with helpers.use_plan(lf.plan({"hr": cap})), lf.refusals() as refused:
			new_employee().insert(ignore_permissions=True)  # the 10th
			with lf.as_admin(True), self.assertRaises(caps.PlanRefusal) as admin:
				new_employee().insert(ignore_permissions=True)
			with lf.as_admin(False), self.assertRaises(caps.PlanRefusal) as clerk:
				new_employee().insert(ignore_permissions=True)
		self.assertIn(str(cap), str(admin.exception))  # M3 names the cap
		self.assertEqual(str(clerk.exception).strip(), messages.render("M4", units="employees"))
		self.assertEqual(refused.call_count, 2)
		self.assertEqual(refused.call_args.args[1], "hr.employees")

	def test_only_a_free_plan_is_called_free(self):
		"""A paid plan capped by an override or a contract said "Your free ... plan"."""
		hr = lf.base("hr")
		capped = {"value": hr, "behaviour": "hard"}
		for case, row, limits, free in (
			("free plan", {"plan": "free", "is_free": True, "hard_cap": hr}, {}, True),
			("free plan under another name", {"plan": "community", "is_free": True, "hard_cap": hr}, {}, True),
			("older ERP, free", {"plan": "free", "hard_cap": hr}, {}, True),
			("paid, capped by an override", {"plan": "starter", "is_free": False, "hard_cap": hr}, {}, False),
			("paid, a contract's ceiling", {"plan": "enterprise", "is_free": False}, {"hr.employees": capped}, False),
			("older ERP, paid", {"plan": "starter", "hard_cap": hr}, {}, False),
		):
			plan = lf.plan({"hr": None}, limits=limits)
			plan.payload["products"]["hr"].update(row)
			with self.subTest(case), helpers.use_plan(plan), lf.refusals(), lf.as_admin(True):
				with self.assertRaises(caps.PlanRefusal) as refused:
					new_employee().insert(ignore_permissions=True)
				text = str(refused.exception)
				self.assertIn(f"plan includes up to {hr} employees", text)
				self.assertEqual("Your free" in text, free, text)
				self.assertEqual("move to a paid plan" in text, free, text)
				self.assertEqual("please contact" in text, not free, text)
				self.assertNotIn("{", text)
				self.assertEqual(messages.limit_refused("hr.employees", cap=hr, units="employees", product_code="hr", is_admin=True), text)

	def test_l2_reactivation_counts_as_adding(self):
		inactive = lf.employee(status="Inactive")
		leaver = lf.employee()
		cap = lf.base("hr")
		with helpers.use_plan(lf.plan({"hr": cap})), lf.refusals():
			doc = frappe.get_doc("Employee", inactive)
			doc.status = "Active"
			with self.assertRaises(caps.PlanRefusal):
				doc.save(ignore_permissions=True)
			gone = frappe.get_doc("Employee", leaver)
			gone.status = "Left"
			gone.relieving_date = "2024-06-30"
			gone.save(ignore_permissions=True)
			doc = frappe.get_doc("Employee", inactive)
			doc.status = "Active"
			doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Employee", inactive, "status"), "Active")

	def test_l3_import_saves_up_to_the_cap(self):
		cap = lf.base("hr") + 1
		saved, failed = 0, 0
		with helpers.use_plan(lf.plan({"hr": cap})), lf.refusals(), lf.as_admin(False):
			frappe.flags.in_import = True
			try:
				for _ in range(3):
					try:
						new_employee().insert(ignore_permissions=True)
						saved += 1
					except caps.PlanRefusal as e:
						self.assertIn("cannot add more", str(e))
						failed += 1
			finally:
				frappe.flags.in_import = False
		self.assertEqual((saved, failed), (1, 2))

	def test_l4_company_ceiling_applies_to_that_company_only(self):
		cap_a = lf.base("hr", A)
		limits = {"hr.employees": [{"value": cap_a, "behaviour": "hard", "company": A}]}
		with helpers.use_plan(lf.plan({"hr": None}, limits=limits)), lf.refusals():
			with self.assertRaises(caps.PlanRefusal):
				new_employee(A).insert(ignore_permissions=True)
			new_employee(B).insert(ignore_permissions=True)


class TestAssetAndSeatCaps(lf.TestCase):
	def test_l5_twenty_sixth_asset_draft_refused(self):
		cap = lf.base("asset")
		doc = frappe._dict(doctype="Asset", company=A)
		with helpers.use_plan(lf.plan({"asset": cap})), lf.refusals(), lf.as_admin(True):
			with self.assertRaises(caps.PlanRefusal) as e:
				caps.asset_before_insert(doc)
		self.assertIn("assets", str(e.exception))

	def test_l6_invitation_accept_refused_when_agents_full(self):
		cap = lf.base("helpdesk")
		lf.user("l6@example.com")
		with helpers.use_plan(lf.plan({"helpdesk": cap})), lf.refusals():
			with self.assertRaises(caps.PlanRefusal):
				# helpdesk/hooks/user_invitation.create_agent inserts with ignore_permissions
				frappe.get_doc({"doctype": "HD Agent", "user": "l6@example.com", "agent_name": "l6", "is_active": 1}).insert(True)
		self.assertFalse(frappe.db.exists("HD Agent", {"user": "l6@example.com"}))
		self.assertNotIn("Agent", frappe.get_roles("l6@example.com"))

	def test_l7_switching_an_agent_on_through_set_value(self):
		name = lf.agent("l7@example.com", active=0)
		cap = lf.base("helpdesk")
		with helpers.use_plan(lf.plan({"helpdesk": cap})), lf.refusals():
			with self.assertRaises(caps.PlanRefusal):
				frappe.client.set_value("HD Agent", name, "is_active", 1)

	def test_l8_agent_role_alone_refused_at_user_save(self):
		lf.user("l8@example.com")
		cap = lf.base("helpdesk")
		with helpers.use_plan(lf.plan({"helpdesk": cap})), lf.refusals():
			doc = frappe.get_doc("User", "l8@example.com")
			doc.append_roles("Agent")
			with self.assertRaises(caps.PlanRefusal):
				doc.save(ignore_permissions=True)

	def test_l9_record_for_a_role_only_agent_is_not_counted_twice(self):
		lf.user("l9@example.com", roles=("Agent",))
		cap = lf.base("helpdesk")  # the role-only agent is already counted
		with helpers.use_plan(lf.plan({"helpdesk": cap})), lf.refusals():
			frappe.get_doc({"doctype": "HD Agent", "user": "l9@example.com", "agent_name": "l9", "is_active": 1}).insert(True)
		self.assertEqual(lf.base("helpdesk"), cap)

	def test_l10_crm_add_existing_users_over_the_cap(self):
		from frappe_ticktix.plugins.limits import crm_roles

		lf.user("l10@example.com")
		cap = lf.base("crm")
		with helpers.use_plan(lf.plan({"crm": cap})), lf.refusals(), lf.as_admin(True):
			with self.assertRaises(caps.PlanRefusal):
				crm_roles.add_existing_users(["l10@example.com"])
		self.assertNotIn("CRM Agent", frappe.get_roles("l10@example.com"))

	def test_l11_company_admin_gives_themselves_the_seat(self):
		from frappe_ticktix.plugins.entitlements.company_admin import sync_company_admins
		from frappe_ticktix.plugins.limits import crm_roles

		email = lf.user("l11@example.com", roles=("System Manager",))
		frappe.db.set_value("User", email, "ticktix_company_admin", 1)
		before = lf.base("crm")
		with helpers.use_plan(lf.plan({"crm": before + 1})), lf.refusals():
			crm_roles.grant_crm_agent(email)
			sync_company_admins()
		roles = frappe.get_roles(email)
		self.assertIn("CRM Agent", roles)
		self.assertIn("Sales User", roles)
		self.assertEqual(lf.base("crm"), before + 1)

	def test_l12_paid_plan_fourth_agent_allowed(self):
		lf.agent("l12a@example.com")
		with helpers.use_plan(lf.plan({"helpdesk": None})), lf.refusals() as refused:
			lf.user("l12@example.com")
			frappe.get_doc({"doctype": "HD Agent", "user": "l12@example.com", "agent_name": "l12", "is_active": 1}).insert(True)
		refused.assert_not_called()

	def test_l13_paid_assets_never_refused(self):
		with helpers.use_plan(lf.plan({"asset": None})), lf.refusals() as refused:
			for _ in range(4):
				caps.asset_before_insert(frappe._dict(doctype="Asset", company=A))
		refused.assert_not_called()

	def test_l14_l15_fair_use_volumes_never_refused_here(self):
		"""Tickets and leads have no hard cap; WP5 adds no check on them (WP3 warns)."""
		with helpers.use_plan(lf.plan({"helpdesk": 2, "crm": 2})), lf.refusals() as refused:
			hooks = frappe.get_hooks("doc_events")
			for doctype in ("HD Ticket", "CRM Lead"):
				for handlers in (hooks.get(doctype) or {}).values():
					handlers = handlers if isinstance(handlers, list) else [handlers]
					self.assertFalse(any("limits.caps" in h for h in handlers), doctype)
		refused.assert_not_called()


class TestStorage(lf.TestCase):
	def storage_plan(self, gb=0.5, behaviour="hard"):
		return lf.plan({"hr": None}, limits={"platform.storage_gb": {"value": gb, "behaviour": behaviour}})

	def test_l16_upload_that_crosses_the_ceiling_is_refused(self):
		count_before = frappe.db.count("File")
		with helpers.use_plan(self.storage_plan()), lf.refusals() as refused, \
			mock.patch.object(storage, "used_bytes", return_value=int(0.4 * GB)):
			frappe.get_doc({"doctype": "File", "file_name": "small-l16.txt", "content": b"x" * 10, "is_private": 1}).insert(ignore_permissions=True)
			with mock.patch.object(storage, "used_bytes", return_value=int(0.5 * GB) - 5), \
				self.assertRaises(caps.PlanRefusal) as e:
				frappe.get_doc({"doctype": "File", "file_name": "big-l16.txt", "content": b"y" * 10, "is_private": 1}).insert(ignore_permissions=True)
		self.assertEqual(str(e.exception).strip(), messages.render("M6"))
		self.assertEqual(refused.call_args.args[1], "platform.storage_gb")
		self.assertEqual(frappe.db.count("File"), count_before + 1)
		self.assertFalse(frappe.db.exists("File", {"file_name": "big-l16.txt"}))
		self.assertFalse(os.path.exists(frappe.get_site_path("private", "files", "big-l16.txt")))

	def test_l17_old_file_manager_path_refused(self):
		from frappe.utils.file_manager import save_file

		with helpers.use_plan(self.storage_plan()), lf.refusals(), \
			mock.patch.object(storage, "used_bytes", return_value=int(0.5 * GB)):
			with self.assertRaises(caps.PlanRefusal):
				save_file("old-l17.txt", b"z" * 10, "User", "Administrator", is_private=1)

	def test_l18_unlimited_storage_never_refuses(self):
		with helpers.use_plan(self.storage_plan(gb=None, behaviour="unlimited")), \
			mock.patch.object(storage, "used_bytes", return_value=30 * GB):
			storage.before_write_file(file_size=GB)

	def test_l19_email_to_ticket_attachment_kept_when_full(self):
		frappe.local.job = frappe._dict(method=storage.EMAIL_PULL_JOBS[0])
		with helpers.use_plan(self.storage_plan()), lf.refusals() as refused, \
			mock.patch.object(storage, "used_bytes", return_value=GB):
			storage.before_write_file(file_size=1000)
		refused.assert_not_called()

	def test_used_bytes_follows_uploads_and_deletions_between_counts(self):
		frappe.cache.set_value(storage.CACHE_KEY, 1000)
		storage.after_insert(frappe._dict(is_folder=0, file_size=500))
		self.assertEqual(storage.used_bytes(), 1500)
		storage.on_trash(frappe._dict(is_folder=0, file_size=700))
		self.assertEqual(storage.used_bytes(), 800)
