"""WP2 gates: the G-tests for what WP2 added on top of the engine (wp2-gates.md §13).

G-1 to G-10, G-21 to G-24 and G-53 to G-57 are covered by the engine's own suites under
``plugins/entitlements/tests``. Each test here names the G-test it answers.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from werkzeug.exceptions import HTTPException
from werkzeug.wrappers import Response

from frappe_ticktix.plugins.entitlements import api, checks, registry, upgrade_check
from frappe_ticktix.plugins.entitlements.guards import (
	api_limit,
	records,
	settings,
	spa,
	staff_lists,
	write_guards,
)
from frappe_ticktix.plugins.entitlements.tests import helpers


def plan_with(*features, products=None, limits=None):
	return helpers.build_plan(
		products=products
		or {"hr": {"plan": "starter", "plan_label": "Starter", "meter": "hr.employees"}},
		features=list(features),
		limits=limits or {},
	)


class _Base(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()
		for name in ("request", "ticktix_auth"):
			if hasattr(frappe.local, name):
				delattr(frappe.local, name)


class TestRecordRules(_Base):
	def test_g11_helpdesk_rules_hidden_crm_rules_kept(self):
		with helpers.use_plan(plan_with("helpdesk.core", "crm.core", "crm.assignment")):
			hd = frappe._dict(doctype="Assignment Rule", document_type="HD Ticket")
			lead = frappe._dict(doctype="Assignment Rule", document_type="CRM Lead")
			self.assertEqual(records.refused_key(hd, "read"), "helpdesk.assignment")
			self.assertIsNone(records.refused_key(lead, "read"))
			self.assertIn("HD Ticket", records.condition("Assignment Rule"))

	def test_g43_deal_status_reads_but_does_not_write(self):
		with helpers.use_plan(plan_with("crm.core")):
			doc = frappe._dict(doctype="CRM Deal Status", name="Won")
			self.assertIsNone(records.refused_key(doc, "read"))
			self.assertEqual(records.refused_key(doc, "write"), "crm.custom_pipeline")
			# the list is not narrowed: every stage stays visible
			self.assertEqual(records.condition("CRM Deal Status"), "")
		with helpers.use_plan(plan_with("crm.core", "crm.custom_pipeline")):
			self.assertIsNone(records.refused_key(doc, "write"))

	def test_g59_client_made_hd_ticket_field_refused_template_default_kept(self):
		with helpers.use_plan(plan_with("helpdesk.core")):
			field = frappe._dict(doctype="Custom Field", dt="HD Ticket", name="HD Ticket-x", module=None)
			self.assertEqual(records.refused_key(field, "create"), "helpdesk.custom_fields")
			default = frappe._dict(doctype="HD Ticket Template", name="Default")
			self.assertIsNone(records.refused_key(default, "write"))

	def test_g60_g61_our_form_scripts_read_never_written(self):
		with helpers.use_plan(plan_with("helpdesk.core", "custom.browser_scripts")):
			ours = frappe._dict(doctype="HD Form Script", name="Ticktix On Duty")
			self.assertIsNone(records.refused_key(ours, "read"))
			for ptype in ("write", "delete"):
				self.assertEqual(records.refused_key(ours, ptype), "platform.running_the_site")

	def test_g17_g18_supporting_records(self):
		assets = {"asset": {"plan": "band-1-100", "plan_label": "1-100", "meter": "asset.count"}}
		with helpers.use_plan(plan_with("asset.register", products=assets)):
			self.assertIn("is_fixed_asset", records.support_for("Item").condition)
			asset_item = frappe.get_doc({"doctype": "Item", "is_fixed_asset": 1})
			other_item = frappe.get_doc({"doctype": "Item", "is_fixed_asset": 0})
			self.assertTrue(records.support_allows(asset_item, "write"))
			self.assertFalse(records.support_allows(other_item, "read"))
			je = records.support_for("Journal Entry")
			self.assertEqual(je.access, "read")
			self.assertIn("Depreciation Entry", je.condition)
			# read only: a client never makes a Journal Entry through this door
			self.assertFalse(records.support_allows(frappe.get_doc({"doctype": "Journal Entry"}), "create"))
			self.assertTrue(records.opening_refused("Account"))


class TestWriteGuards(_Base):
	def test_g44_assignment_rule_saved_switched_off(self):
		rule = frappe.get_doc({"doctype": "Assignment Rule", "document_type": "CRM Lead", "disabled": 0})
		with helpers.use_plan(plan_with("crm.core")):
			write_guards.assignment_rule(rule)
		self.assertEqual(rule.disabled, 1)

		rule.disabled = 0
		with helpers.use_plan(plan_with("crm.core", "crm.assignment")):
			write_guards.assignment_rule(rule)
		self.assertEqual(rule.disabled, 0)

	def test_helpdesk_own_rotation_follows_the_plan(self):
		"""PO-8: Support Rotation is off on Free (D40), quietly, and runs from Starter."""
		rule = frappe.get_doc({"doctype": "Assignment Rule", "document_type": "HD Ticket", "disabled": 0})
		rule.name = "Billing - Support Rotation"
		with helpers.use_plan(plan_with("helpdesk.core")), mock.patch.object(frappe, "msgprint") as shown:
			write_guards.assignment_rule(rule)
		self.assertEqual(rule.disabled, 1)
		shown.assert_not_called()
		rule.disabled = 0
		with helpers.use_plan(plan_with("helpdesk.core", "helpdesk.assignment")):
			write_guards.assignment_rule(rule)
		self.assertEqual(rule.disabled, 0)

	def test_rules_switched_off_by_the_plan_come_back_on_upgrade(self):
		"""D13: upgrading restores everything; a rule the client switched off stays off."""
		def rule(name, disabled):
			doc = frappe.get_doc({"doctype": "Assignment Rule", "name": name, "document_type": "HD Ticket",
				"disabled": disabled, "rule": "Round Robin", "priority": 0,
				"assign_condition": "status == 'Open'"})
			doc.db_insert()
			return name

		frappe.db.set_default(write_guards.SWITCHED_RULES, "[]")
		ours = rule("WP Test - Support Rotation", 0)
		theirs = rule("WP Test client off", 1)
		with helpers.use_plan(plan_with("helpdesk.core")):
			self.assertGreaterEqual(write_guards.disable_assignment_rules(), 1)
		self.assertEqual(frappe.db.get_value("Assignment Rule", ours, "disabled"), 1)
		with helpers.use_plan(plan_with("helpdesk.core", "helpdesk.assignment")):
			write_guards.disable_assignment_rules()
		self.assertEqual(frappe.db.get_value("Assignment Rule", ours, "disabled"), 0)
		self.assertEqual(frappe.db.get_value("Assignment Rule", theirs, "disabled"), 1)
		self.assertNotIn(ours, write_guards._switched())

	def test_po7_po11_placements(self):
		self.assertEqual(registry.keys_for_doctype("Asset Request"), ("asset.register",))
		self.assertEqual(registry.keys_for_doctype("Bank Details Change Request"), ("hr.self_service",))
		for doctype in ("Web Page", "Website Theme", "Website Script"):
			self.assertEqual(registry.keys_for_doctype(doctype, "Website"), ("custom.browser_scripts",))
		self.assertEqual(
			set(registry.keys_for_doctype("Website Settings", "Website")),
			{"custom.browser_scripts", "platform.custom_branding"},
		)
		from frappe_ticktix.plugins.entitlements.guards import docs

		page = frappe.get_doc({"doctype": "Web Page", "title": "WP Test page", "route": "wp-test-page"})
		with helpers.use_plan(plan_with("helpdesk.core")):
			with self.assertRaises(checks.FeatureNotInPlan):
				docs.before_insert(page)
		with helpers.use_plan(plan_with("helpdesk.core", "custom.browser_scripts")):
			docs.before_insert(page)

	def test_g37_g38_one_enabled_team_without_teams(self):
		team = frappe.get_doc({"doctype": "HD Team", "team_name": "Second", "disabled": 0})
		with mock.patch.object(write_guards.frappe.db, "count", return_value=1):
			with helpers.use_plan(plan_with("helpdesk.core")):
				with self.assertRaises(checks.FeatureNotInPlan):
					write_guards.hd_team(team)
			with helpers.use_plan(plan_with("helpdesk.core", "helpdesk.teams")):
				write_guards.hd_team(team)
		with mock.patch.object(write_guards.frappe.db, "count", return_value=0):
			with helpers.use_plan(plan_with("helpdesk.core")):
				write_guards.hd_team(team)

	def test_g52_eleventh_custom_doctype(self):
		doc = frappe._dict(doctype="DocType", custom=1)
		plan = plan_with("custom.build", limits={"custom.doctypes": {"value": 10, "behaviour": "hard"}})
		with helpers.use_plan(plan):
			with mock.patch.object(write_guards.frappe.db, "count", return_value=10):
				with self.assertRaises(checks.FeatureNotInPlan):
					write_guards.custom_doctype(doc)
			with mock.patch.object(write_guards.frappe.db, "count", return_value=9):
				write_guards.custom_doctype(doc)

	def test_g45_g46_api_key_needs_integrations(self):
		user = frappe.get_doc(
			{"doctype": "User", "email": "wp2-api@example.com", "first_name": "Api", "api_key": "abc"}
		)
		with helpers.use_plan(helpers.hr_free()):
			with self.assertRaises(checks.FeatureNotInPlan):
				write_guards.api_key(user)
		with helpers.use_plan(plan_with("hr.core", "platform.integrations")):
			write_guards.api_key(user)

	def test_g26_g27_g28_self_service(self):
		doc = frappe._dict(doctype="Attendance Request")
		with helpers.use_plan(helpers.hr_free()):
			with mock.patch.object(write_guards.frappe, "get_roles", return_value=["Employee"]):
				with self.assertRaises(checks.FeatureNotInPlan):
					write_guards.self_service(doc)
			with mock.patch.object(
				write_guards.frappe, "get_roles", return_value=["Employee", "HR Manager"]
			):
				write_guards.self_service(doc)
		with helpers.use_plan(plan_with("hr.core", "hr.self_service")):
			with mock.patch.object(write_guards.frappe, "get_roles", return_value=["Employee"]):
				write_guards.self_service(doc)


class TestSettings(_Base):
	def test_statutory_switches_forced_off(self):
		if not frappe.db.exists("DocType", "Payroll Settings"):
			self.skipTest("HRMS not installed")
		doc = frappe.get_single("Payroll Settings")
		if not doc.meta.has_field("enable_epf"):
			self.skipTest("india_payroll not installed")
		doc.enable_epf = 1
		with helpers.use_plan(plan_with("hr.core", "payroll.core")):
			self.assertGreaterEqual(settings._force_off_values(doc), 1)
		self.assertEqual(doc.enable_epf, 0)

	def test_g39_team_restriction_forced_off(self):
		if not frappe.db.exists("DocType", "HD Settings"):
			self.skipTest("Helpdesk not installed")
		doc = frappe.get_single("HD Settings")
		doc.restrict_tickets_by_agent_group = 1
		with helpers.use_plan(plan_with("helpdesk.core")):
			settings._force_off_values(doc)
		self.assertEqual(doc.restrict_tickets_by_agent_group, 0)


class TestApiLimit(_Base):
	def _request(self, header="token a:b"):
		frappe.local.request = SimpleNamespace(path="/api/method/x", headers={"Authorization": header})

	def test_screens_and_mobile_are_never_counted(self):
		frappe.local.request = SimpleNamespace(path="/api/method/x", headers={})
		self.assertEqual(api_limit.request_kind(), "session")
		self._request("Bearer x")
		frappe.local.ticktix_auth = {"kind": "jwt", "client": "mobile"}
		with mock.patch.object(api_limit, "_is_mobile_client", return_value=True):
			self.assertEqual(api_limit.request_kind(), "mobile")
			with helpers.use_plan(helpers.hr_free()):
				api_limit.check()

	def test_g45_integration_call_refused_without_the_key(self):
		self._request()
		with helpers.use_plan(helpers.hr_free()):
			with self.assertRaises(checks.FeatureNotInPlan):
				api_limit.check()

	def test_g47_over_the_hour_gets_429_with_retry_after(self):
		self._request()
		frappe.local.response_headers = {}
		frappe.cache.delete_value(api_limit.counter_key(datetime.now()))
		plan = plan_with(
			"hr.core",
			"platform.integrations",
			limits={"platform.api_calls_per_hour": {"value": 2, "behaviour": "hard"}},
		)
		try:
			with helpers.use_plan(plan):
				api_limit.check()
				api_limit.check()
				with self.assertRaises(frappe.TooManyRequestsError):
					api_limit.check()
			self.assertIn("Retry-After", frappe.local.response_headers)
		finally:
			frappe.cache.delete_value(api_limit.counter_key(datetime.now()))


class TestSpa(_Base):
	def _get(self, path):
		frappe.local.request = SimpleNamespace(method="GET", path=path, headers={})

	def test_g32_no_hr_product_goes_to_not_in_plan(self):
		self._get("/hrms/home")
		plan = plan_with("crm.core", products={"crm": {"plan": "free", "plan_label": "Free", "meter": "crm.users"}})
		with helpers.use_plan(plan):
			with self.assertRaises(HTTPException) as caught:
				spa.route_guard()
		self.assertIn("/not-in-plan?key=hr.core", caught.exception.response.headers["Location"])

	def test_g30_hidden_route_goes_home_and_script_is_injected(self):
		with helpers.use_plan(helpers.hr_free()):
			self.assertIn("salary-slips", spa.hidden_hrms_routes())
			self._get("/hrms/salary-slips/x")
			with self.assertRaises(HTTPException) as caught:
				spa.route_guard()
			self.assertEqual(caught.exception.response.headers["Location"], "/hrms/home")

			response = Response("<html><head></head><body></body></html>", content_type="text/html")
			spa.inject_script(response=response, request=SimpleNamespace(path="/hrms/home"))
			self.assertIn("ticktix_spa_gate.js", response.get_data(as_text=True))

	def test_open_app_passes(self):
		self._get("/hrms/home")
		with helpers.use_plan(helpers.hr_free()):
			spa.route_guard()

	def test_g35_whatsapp_off_without_the_key(self):
		with helpers.use_plan(plan_with("crm.core")):
			self.assertFalse(spa.crm_whatsapp_enabled())


class TestStaffLists(_Base):
	def test_g58_staff_left_out(self):
		rows = [frappe._dict(name="client@example.com"), frappe._dict(name="staff@example.com")]
		with mock.patch.object(staff_lists, "staff_user_names", return_value={"staff@example.com"}):
			with mock.patch.object(staff_lists.checks, "is_staff", return_value=False):
				self.assertEqual([r.name for r in staff_lists._hide(rows)], ["client@example.com"])
				with self.assertRaises(frappe.DoesNotExistError):
					staff_lists._refuse_staff_targets(["staff@example.com"])
			with mock.patch.object(staff_lists.checks, "is_staff", return_value=True):
				self.assertEqual(len(staff_lists._hide(rows)), 2)

	def test_g58_hd_agent_condition(self):
		with mock.patch.object(staff_lists.checks, "is_staff", return_value=False):
			with mock.patch.object(staff_lists.checks, "is_control_plane", return_value=False):
				self.assertIn("ticktix_staff_zitadel_id", staff_lists.hd_agent_query_conditions())


class TestPagesAndUpgradeCheck(_Base):
	def test_lock_message_is_text_for_a_known_key(self):
		with helpers.use_plan(helpers.hr_free()):
			text = api.lock_message("payroll.core")
		self.assertTrue(text)
		self.assertNotIn("{", text)

	def test_lock_message_unknown_key(self):
		self.assertEqual(api.lock_message("no.such"), "This is not included in your plan.")

	def test_every_registry_reference_resolves(self):
		self.assertEqual(upgrade_check.broken_references(), [])

	def test_record_rule_doctypes_count_as_placed(self):
		self.assertIn("HD Ticket Template", registry.RECORD_DOCTYPES)
		self.assertIn("CRM Deal Status", registry.RECORD_DOCTYPES)
