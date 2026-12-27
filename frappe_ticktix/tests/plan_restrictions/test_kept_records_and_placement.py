"""D69 (records of a feature no longer on the plan stay readable) and D70 (upstream methods
placed by where they live, with a frozen known list)."""

from __future__ import annotations

from unittest import mock

import frappe

from frappe_ticktix.plugins.entitlements import cache, checks, messages, placement, upgrade_check
from frappe_ticktix.plugins.entitlements.guards import (
	docs, frontend, kept_records, navigation, request as request_guard, spa,
)
from frappe_ticktix.tests.plan_restrictions import fixtures as fx
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf
from frappe_ticktix.tests.plan_restrictions.limits_fixtures import A

STARTER = fx.plan(hr="starter")
PRO = fx.plan(hr="professional")


def refused(call) -> bool:
	try:
		call()
	except (checks.FeatureNotInPlan, frappe.PermissionError, frappe.DoesNotExistError):
		return True
	return False


def via(path, method="GET", **form):
	def call():
		previous = frappe.local.form_dict
		had = hasattr(frappe.local, "request")
		frappe.local.form_dict = frappe._dict(form)
		frappe.local.request = frappe._dict(path=path, method=method, headers={})
		try:
			request_guard._check(path)
		finally:
			frappe.local.form_dict = previous
			if not had:
				del frappe.local.request
	return call


def slip(name="WP8-D69-SLIP"):
	doc = frappe.get_doc({"doctype": "Salary Slip", "employee": "X", "start_date": "2026-03-01",
	                      "end_date": "2026-03-31", "docstatus": 1, "company": A})
	doc.name = name
	doc.db_insert()
	cache.clear()
	return name


class TestKeptRecords(lf.TestCase):
	def setUp(self):
		frappe.db.delete("Salary Slip")
		cache.clear()

	def test_never_had_it_still_meets_the_plan_page(self):
		with fx.set_plan(STARTER):
			self.assertFalse(kept_records.readable("Salary Slip"))
			self.assertEqual(docs.permission_query_conditions(doctype="Salary Slip"), "1=0")
			self.assertTrue(refused(via("/api/method/frappe.desk.reportview.get", doctype="Salary Slip")))
			self.assertIn("salary-slip", frontend.mobile_app_views()["withheld"])
			self.assertIn("salary-slips", spa.hidden_hrms_routes())

	def test_existing_records_list_open_print_export(self):
		name = slip()
		with fx.set_plan(STARTER):
			self.assertTrue(kept_records.readable("Salary Slip"))
			self.assertEqual(docs.permission_query_conditions(doctype="Salary Slip"), "")
			doc = frappe.get_doc("Salary Slip", name)
			for ptype in ("read", "print", "export"):
				self.assertTrue(docs.has_permission(doc, ptype=ptype), ptype)
			# the feature's reports stay locked: Frappe asks for "report" before running one
			self.assertFalse(docs.has_permission(doc, ptype="report"))
			for method in ("frappe.desk.reportview.get", "frappe.desk.form.load.getdoc", "frappe.client.get_list"):
				self.assertFalse(refused(via(f"/api/method/{method}", doctype="Salary Slip")), method)
			self.assertFalse(refused(via("/api/resource/Salary Slip")))
			# the list saves the user's own view settings as it opens (browser check, 14 Dec 2026)
			self.assertFalse(refused(via("/api/method/frappe.model.utils.user_settings.save", "POST",
			                             doctype="Salary Slip", user_settings="{}")))

	def test_nothing_can_be_changed(self):
		name = slip()
		with fx.set_plan(STARTER):
			doc = frappe.get_doc("Salary Slip", name)
			for ptype in ("write", "create", "submit", "cancel", "delete"):
				self.assertFalse(docs.has_permission(doc, ptype=ptype), ptype)
			self.assertTrue(refused(lambda: docs._refuse_if_feature_off(frappe.new_doc("Salary Slip"))))
			# a report runs with only its name, as the desk sends it (browser check, 14 Dec 2026)
			self.assertTrue(refused(via("/api/method/frappe.desk.query_report.run", report_name="Salary Register")))
		with fx.set_plan(PRO):
			self.assertFalse(refused(via("/api/method/frappe.desk.query_report.run", report_name="Salary Register")))
		with fx.set_plan(STARTER):
			for method in ("frappe.client.insert", "frappe.client.save", "frappe.client.delete",
			               "frappe.desk.query_report.run"):
				self.assertTrue(refused(via(f"/api/method/{method}", "POST", doctype="Salary Slip")), method)
			self.assertTrue(refused(via("/api/resource/Salary Slip", "POST")))
			self.assertTrue(refused(via("/api/resource/Salary Slip/x", "PUT")))
			# the feature's own actions stay locked (D70 places them under the doctype)
			self.assertTrue(refused(via("/api/method/hrms.payroll.doctype.payroll_entry.payroll_entry.get_start_end_dates", "POST")))

	def test_m5_on_opening(self):
		name = slip()
		with fx.set_plan(STARTER):
			doc = frappe.get_doc("Salary Slip", name)
			kept_records.onload(doc)
			self.assertEqual(doc.get_onload().get("ticktix_read_only"),
			                 messages.render("M5", record="salary slip"))
		with fx.set_plan(PRO):
			doc = frappe.get_doc("Salary Slip", name)
			kept_records.onload(doc)
			self.assertIsNone(doc.get_onload().get("ticktix_read_only"))

	def test_admin_reaches_it_from_the_menu_and_employees_in_the_app(self):
		slip()
		with fx.set_plan(STARTER):
			with mock.patch.object(navigation, "_is_admin", return_value=True):
				self.assertEqual(navigation._state_for_doctype("Salary Slip"), navigation.VISIBLE)
				# its reports keep their lock (browser check, 14 Dec 2026)
				self.assertEqual(navigation._state_for_report("Salary Register"), navigation.LOCKED)
			self.assertIn("salary-slip", frontend.mobile_app_views()["allowed"])
			self.assertNotIn("salary-slips", spa.hidden_hrms_routes())

	def test_no_add_button_for_kept_records(self):
		"""Browser check, 14 Dec 2026: the kept Salary Slip list still offered Add."""
		slip()
		boot = {"user": {"can_create": ["Salary Slip", "Employee", "ToDo"]}}
		with fx.set_plan(STARTER):
			navigation._prune_create(boot)
		self.assertEqual(boot["user"]["can_create"], ["Employee", "ToDo"])
		boot = {"user": {"can_create": ["Salary Slip"]}}
		with fx.set_plan(PRO):
			navigation._prune_create(boot)
		self.assertEqual(boot["user"]["can_create"], ["Salary Slip"])

	def test_scope(self):
		for key in ("payroll.core", "hr.expenses", "hr.recruitment", "asset.repair", "helpdesk.telephony"):
			self.assertTrue(kept_records.keeps_records(key), key)
		for key in ("helpdesk.teams", "crm.assignment", "crm.custom_pipeline", "custom.build",
		            "platform.integrations", "erp.legacy_crm", "erp.legacy_support"):
			self.assertFalse(kept_records.keeps_records(key), key)

	def test_a_single_doctype_never_counts_as_records(self):
		with fx.set_plan(STARTER):
			self.assertFalse(kept_records.has_records("Payroll Settings"))


class TestPlacement(lf.TestCase):
	def test_rules(self):
		cases = {
			"hrms.payroll.doctype.salary_slip.salary_slip.make_salary_slip_from_timesheet": ("doctype", "Salary Slip"),
			"erpnext.controllers.queries.employee_query": ("open", None),
			"erpnext.stock.get_item_details.get_item_details": ("open", None),
			"frappe.client.get_list": ("open", None),
			"helpdesk.api.config.get_config": ("keys", None),
			"crm.api.session.get_users": ("keys", None),
		}
		for method, (kind, doctype) in cases.items():
			with self.subTest(method=method):
				placed = placement.place(method)
				self.assertEqual(placed.kind, kind)
				if doctype:
					self.assertEqual(placed.doctype, doctype)

	def test_a_module_method_follows_its_module(self):
		placed = placement.place("erpnext.selling.page.point_of_sale.point_of_sale.get_items")
		self.assertEqual((placed.kind, placed.keys), ("keys", ("erp.selling",)))
		with fx.set_plan(fx.plan(asset="operations")):
			self.assertTrue(refused(via("/api/method/erpnext.selling.page.point_of_sale.point_of_sale.get_items", "POST")))

	def test_a_shared_utility_stays_open_on_any_plan(self):
		with fx.set_plan(fx.plan(asset="free")):
			self.assertFalse(refused(via("/api/method/erpnext.controllers.queries.employee_query", "POST")))
			self.assertFalse(refused(via("/api/method/erpnext.stock.get_item_details.get_item_details", "POST")))
			# found by the browser click-through: Payroll Entry, Expense Claim and Asset call it on load
			self.assertFalse(refused(via("/api/method/erpnext.accounts.doctype.accounting_dimension.accounting_dimension.get_dimensions", "POST")))
			self.assertTrue(refused(via("/api/method/erpnext.accounts.doctype.accounting_dimension.accounting_dimension.disable_dimension", "POST")))

	def test_a_form_may_load_a_select_only_doctype_but_not_open_it(self):
		"""Browser check, 14 Dec 2026: Payroll Entry loads Cost Center's fields as it opens."""
		with fx.set_plan(PRO):
			self.assertFalse(refused(via("/api/method/frappe.desk.form.load.getdoctype", doctype="Cost Center")))
			self.assertTrue(refused(via("/api/method/frappe.desk.form.load.getdoc", doctype="Cost Center", name="x")))
			self.assertTrue(refused(via("/api/method/frappe.desk.reportview.get", doctype="Cost Center")))

	def test_a_doctype_method_is_open_when_its_doctype_is(self):
		method = "/api/method/hrms.payroll.doctype.salary_slip.salary_slip.make_salary_slip_from_timesheet"
		with fx.set_plan(STARTER):
			self.assertTrue(refused(via(method, "POST")))
		with fx.set_plan(PRO):
			self.assertFalse(refused(via(method, "POST")))


class TestKnownList(lf.TestCase):
	"""D70: the check fails on a new unplaced method, and the known list may only shrink."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.new, cls.stale = upgrade_check.upstream_methods()

	def test_nothing_new_is_unplaced(self):
		self.assertEqual(self.new, [], "place each against a key, or add a shared exception with its reason")

	def test_the_known_list_only_names_what_is_still_unplaced(self):
		self.assertEqual(self.stale, [], "take these off known_unplaced_methods.json")

	def test_a_new_upstream_method_fails_the_check(self):
		def fake():
			pass
		fake.__module__ = "hrms.api.wp8_new_module"
		fake.__name__ = "wp8_new_method"
		frappe.whitelisted.add(fake)
		try:
			new, _stale = upgrade_check.upstream_methods()
		finally:
			frappe.whitelisted.discard(fake)
		self.assertEqual(new, ["hrms.api.wp8_new_module.wp8_new_method"])


class TestPlanPageWording(lf.TestCase):
	"""Browser check, 14 Dec 2026: lower-case plan badges and internal group headings."""

	def test_feature_groups_are_named(self):
		from frappe_ticktix.plugins.entitlements import api

		self.assertEqual(api._group_label("asset"), "Asset Management")
		self.assertEqual(api._group_label("custom"), "Customisation")
		self.assertEqual(api._group_label("platform"), "Platform")
		with fx.set_plan(PRO):
			for row in api._feature_list(frappe.local.ticktix_plan):
				self.assertNotEqual(row["product_label"], row["product"], row)


class TestPopupTitles(lf.TestCase):
	"""UI recording, 14 Dec 2026: M3 and M7 showed under Frappe's "Message"."""

	def _title_of_last_message(self):
		import json

		return json.loads(frappe.local.message_log[-1]).get("title") if isinstance(frappe.local.message_log[-1], str) else frappe.local.message_log[-1].get("title")

	def test_limit_and_read_only_refusals_carry_a_title(self):
		from frappe_ticktix.plugins.lifecycle import guard
		from frappe_ticktix.plugins.limits import caps

		for call, title in (
			(lambda: caps.refuse("hr.employees", "M3", product="HR and Payroll", cap=10, units="employees"), "Plan limit reached"),
			(lambda: caps.refuse("hr.employees", "M4", units="employees"), "Plan limit reached"),
			(lambda: guard.refuse(doctype="ToDo"), "Account read-only"),
		):
			frappe.local.message_log = []
			with self.subTest(title=title), self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
				call()
			self.assertEqual(self._title_of_last_message(), title)
