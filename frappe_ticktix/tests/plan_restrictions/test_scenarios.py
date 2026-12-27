"""WP8 §3: one test per BRD §10 worked scenario, the site-side part, on BRD §7 tier plans.

Each scenario is told as a story on the plan a real client would have (``fixtures.plan``),
using the package fixtures for records. The ERP-side part of each scenario (billing, invoices,
lifecycle dates) is in ``ticktix_control/tests/test_scenarios.py``, same numbering.

Free hard caps are set relative to what the test site already holds (``caps=``), so a test
proves the rule with one or two records, never hundreds (wp8 §2.1).
"""

from __future__ import annotations

import unittest
from unittest import mock

import frappe
from werkzeug.exceptions import HTTPException
from frappe.utils import add_days, nowdate

from frappe_ticktix.plugins.entitlements import audit, cache, checks, company_admin, messages, registry
from frappe_ticktix.plugins.entitlements.guards import (
	api_limit, docs, frontend, navigation, request as request_guard, settings, staff_lists, write_guards,
)
from frappe_ticktix.plugins.entitlements.meters import common, counters, reporter, seats, snapshot, thresholds
from frappe_ticktix.plugins.lifecycle import actors, automations, banners, guard, payroll, suspended
from frappe_ticktix.plugins.limits import caps, downgrade, freeze, handlers, storage
from frappe_ticktix.tests.plan_restrictions import fixtures as fx
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf
from frappe_ticktix.tests.plan_restrictions import meter_fixtures as mf
from frappe_ticktix.tests.plan_restrictions.limits_fixtures import A, B
from frappe_ticktix.tests.plan_restrictions.test_limits import new_employee

GB = 1024**3
CLIENT = "wp8.client@example.com"
CLERK = "wp8.clerk@example.com"


def refused(call) -> bool:
	try:
		call()
	except (checks.FeatureNotInPlan, frappe.PermissionError, frappe.DoesNotExistError, caps.PlanRefusal):
		return True
	return False


def gate(doctype):
	"""The desk's write gate for a new record of ``doctype``."""
	return lambda: docs._refuse_if_feature_off(frappe.new_doc(doctype))


def url(path, **form):
	def call():
		previous = frappe.local.form_dict
		frappe.local.form_dict = frappe._dict(form)
		try:
			request_guard._check(path)
		finally:
			frappe.local.form_dict = previous
	return call


def reconcile():
	with lf.no_commit():
		return handlers.reconcile()


def codes(user):
	frappe.set_user(user)
	frappe.local.ticktix_client_user = {}
	return [b["code"] for b in banners.compute(user)]


class ScenarioCase(lf.TestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		lf.user(CLIENT, roles=("System Manager",))
		lf.user(CLERK, roles=("Employee",))
		frappe.db.commit()

	def setUp(self):
		frappe.local.ticktix_client_user = {}
		frappe.local.ticktix_inbound = None
		self._no_commit = mock.patch.object(frappe.db, "commit", lambda *a, **k: None)
		self._no_commit.start()

	def tearDown(self):
		self._no_commit.stop()
		frappe.local.ticktix_client_user = {}
		frappe.local.ticktix_inbound = None
		frappe.flags.in_web_form = False
		frappe.flags.in_import = False
		super().tearDown()


class TestScenarios01To10(ScenarioCase):
	def test_s01_the_free_hr_client_grows(self):
		"""Scenario 1, the free HR client grows: 10th accepted, 11th refused, no payroll."""
		p = fx.plan(hr="free", caps={"hr": lf.base("hr") + 1})
		with fx.set_plan(p), lf.refusals() as counted:
			new_employee().insert(ignore_permissions=True)  # the 10th
			with lf.as_admin(True), self.assertRaises(caps.PlanRefusal) as m3:
				new_employee().insert(ignore_permissions=True)
			with lf.as_admin(False), self.assertRaises(caps.PlanRefusal) as m4:
				new_employee().insert(ignore_permissions=True)
			self.assertEqual(str(m4.exception).strip(), messages.render("M4", units="employees"))
			self.assertNotEqual(str(m3.exception).strip(), str(m4.exception).strip())
			self.assertEqual(counted.call_count, 2)
			# payroll never visible: not on Free, hidden from the HR app, its lists empty
			self.assertFalse(checks.has_feature("payroll.core"))
			self.assertEqual(navigation.visibility("payroll.core", is_admin=False), navigation.HIDDEN)
			self.assertIn("salary-slip", frontend.mobile_app_views()["withheld"])
			self.assertEqual(docs.permission_query_conditions(doctype="Salary Slip"), "1=0")

	def test_s02_the_typical_facility_company(self):
		"""Scenario 2, the typical facility company: the report carries 50, 5, 3 and 300."""
		frappe.db.delete("Ticktix Usage Snapshot", {"reading_date": ("between", ["2024-03-01", "2024-03-31"])})
		frappe.db.delete("Ticktix Seat Event", {"occurred_at": ("between", ["2024-03-01", "2024-03-31 23:59:59"])})
		snapshot.upsert("2024-03-05", "hr.employees", "", 50)
		snapshot.upsert("2024-03-05", "asset.count", "", 300)
		for i in range(5):
			mf.seat_event("helpdesk.agents", f"wp8-s02-agent{i}@example.com", "Activate", "2024-03-02 09:00:00")
		for i in range(3):
			mf.seat_event("crm.users", f"wp8-s02-crm{i}@example.com", "Activate", "2024-03-02 09:00:00")
		body = reporter.build_body("2024-03-01", "2024-03-07")
		value = {(r["key"], r["company"]): r["value"] for r in body["readings"] if r["date"] == "2024-03-05"}
		self.assertEqual(value[("hr.employees", "")], 50)
		self.assertEqual(value[("asset.count", "")], 300)
		peaks = {e["key"]: e["peak_value"] for e in body["events"]}
		self.assertGreaterEqual(peaks["helpdesk.agents"], 5)
		self.assertGreaterEqual(peaks["crm.users"], 3)
		self.assertEqual(
			peaks["helpdesk.agents"] - seats.peak("helpdesk.agents", *common.month_bounds("2024-02-01"))[0], 5
		)

	def test_s03_a_seasonal_helpdesk(self):
		"""Scenario 3, a seasonal helpdesk: peak 9 in December, 4 in January."""
		key = "helpdesk.agents"
		frappe.db.delete("Ticktix Seat Event", {"meter_key": key})
		for i in range(4):
			mf.seat_event(key, f"wp8-s03-base{i}@example.com", "Activate", "2023-11-01 09:00:00")
		for i in range(5):
			mf.seat_event(key, f"wp8-s03-extra{i}@example.com", "Activate", "2023-12-03 09:00:00")
			mf.seat_event(key, f"wp8-s03-extra{i}@example.com", "Deactivate", "2023-12-31 18:00:00")
		self.assertEqual(seats.peak(key, *common.month_bounds("2023-12-01"))[0], 9)
		self.assertEqual(seats.peak(key, *common.month_bounds("2024-01-01"))[0], 4)

	def test_s04_a_leaver(self):
		"""Scenario 4, a leaver: counted in March, not in April."""
		name = mf.employee(company=B, status="Left", relieved="2024-03-03")
		mf.version(name, "2024-04-10 09:00:00", ("status", "Active", "Left"))
		before_m = snapshot.month_value("hr.employees", B, "2024-03-01")
		self.assertGreaterEqual(before_m, 1)
		frappe.db.set_value("Employee", name, "relieving_date", "2024-02-20")
		self.assertEqual(snapshot.month_value("hr.employees", B, "2024-03-01"), before_m - 1)
		frappe.db.set_value("Employee", name, "relieving_date", "2024-03-03")
		self.assertEqual(
			snapshot.month_value("hr.employees", B, "2024-04-01"),
			snapshot.month_value("hr.employees", B, "2024-03-01") - 1,
		)

	def test_s05_a_new_block_of_100_assets(self):
		"""Scenario 5, a new block of assets: 348 → 352, nothing blocked, block flag raised."""
		with fx.set_plan(fx.plan(asset="professional")), mock.patch.object(thresholds, "_enqueue_report"):
			with mock.patch.object(counters, "count", return_value=348.0):
				thresholds.evaluate_key("asset.count")
			with mock.patch.object(counters, "count", return_value=352.0):
				notices = thresholds.evaluate_key("asset.count")
				caps.check_cap("asset")  # a paid plan never refuses for count
			self.assertIn("block", [n["kind"] for n in notices])
			self.assertIsNone(fx.plan(asset="professional").payload["products"]["asset"]["hard_cap"])
		frappe.cache.delete_value(thresholds.NOTICES)

	def test_s06_a_downgrade_refuses_new_payroll(self):
		"""Scenario 6, a downgrade, Professional → Starter: new payroll from May refused."""
		with fx.set_plan(fx.plan(hr="professional")):
			self.assertFalse(refused(gate("Salary Slip")))
			self.assertFalse(refused(gate("Payroll Entry")))
		with fx.set_plan(fx.plan(hr="starter")):
			self.assertTrue(refused(gate("Salary Slip")))
			self.assertTrue(refused(gate("Payroll Entry")))
			self.assertTrue(refused(url("/api/resource/Salary Slip")))

	def test_s06b_earlier_slips_stay_viewable(self):
		"""Scenario 6, BR-7.3 and D69: old payslips stay viewable after a move from Professional
		to Starter, and cannot be changed."""
		slip = frappe.get_doc({"doctype": "Salary Slip", "employee": "X", "start_date": "2026-03-01",
		                       "end_date": "2026-03-31", "docstatus": 1, "company": A})
		slip.name = "WP8-S06-SLIP"
		slip.db_insert()
		with fx.set_plan(fx.plan(hr="starter")):
			self.assertNotEqual(docs.permission_query_conditions(doctype="Salary Slip"), "1=0")
			self.assertTrue(docs.has_permission(frappe.get_doc("Salary Slip", slip.name), ptype="read"))
			self.assertFalse(docs.has_permission(frappe.get_doc("Salary Slip", slip.name), ptype="write"))
			self.assertIn("salary-slip", frontend.mobile_app_views()["allowed"])

	def test_s07_unpaid(self):
		"""Scenario 7, unpaid: grace banner, read-only with the payroll exception, paused page."""
		end = add_days(nowdate(), 10)
		with fx.set_plan(fx.plan(hr="professional", state="grace",
		                         subscription={"due_date": nowdate(), "grace_end": add_days(nowdate(), 15)})):
			self.assertIn("B4", codes(CLIENT))
			frappe.set_user(CLIENT)
			frappe.get_doc({"doctype": "ToDo", "description": "grace"}).insert()
		with fx.set_plan(fx.plan(hr="professional", state="read_only", subscription={"readonly_end": end})):
			self.assertIn("B5", codes(CLIENT))
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			self.assertTrue(refused(lambda: frappe.get_doc({"doctype": "ToDo", "description": "ro"}).insert()))
			guard.check_write(frappe.get_doc({"doctype": "Payroll Entry", "end_date": add_days(end, -5)}), "before_submit")
		with fx.set_plan(fx.plan(hr="professional", state="suspended")), mock.patch("frappe.sessions.clear_sessions"):
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			frappe.local.request = frappe._dict(path="/app", method="GET")
			with self.assertRaises(HTTPException):  # a real 302 (browser check)
				suspended.check_request()
			self.assertEqual(frappe.local.flags.redirect_location, suspended.PAGE)

	def test_s08_enterprise_per_payslip(self):
		"""Scenario 8, Enterprise per payslip: processed employees counted per company."""
		self.assertIn("payroll.processed_employees", registry.METERS_BY_KEY)
		e1, e2 = lf.employee(A), lf.employee(B)
		for emp, company in ((e1, A), (e1, B), (e2, B)):
			mf.insert_row("Salary Slip", employee=emp, company=company, start_date="2024-03-01",
			              end_date="2024-03-31", posting_date="2024-03-31", docstatus=1)
		ms, me = common.month_bounds("2024-03-01")
		self.assertEqual(counters.payroll_processed(A, ms, me), 1)
		self.assertEqual(counters.payroll_processed(B, ms, me), 2)

	def test_s09_the_back_door(self):
		"""Scenario 9, the back door: Issue and Lead closed; no Sales Invoice on Assets only."""
		with fx.set_plan(fx.plan(hr="professional", helpdesk="professional", crm="professional",
		                         asset="operations")):
			for doctype in ("Issue", "Lead"):
				self.assertTrue(refused(gate(doctype)), doctype)
				self.assertTrue(refused(url(f"/api/resource/{doctype}")), doctype)
		with fx.set_plan(fx.plan(asset="operations")):
			self.assertTrue(refused(gate("Sales Invoice")))
		sales_user = lf.user("wp8-s09-sales@example.com", roles=("Sales User",))
		self.assertNotIn(sales_user, counters.crm_seat_users())

	def test_s10_tamper(self):
		"""Scenario 10, tamper: GPS switched back on is forced off; check-ins keep no location."""
		with fx.set_plan(fx.plan(hr="professional")):
			hr = frappe.new_doc("HR Settings")
			hr.allow_geolocation_tracking = 1
			settings.enforce(hr)
			self.assertEqual(hr.allow_geolocation_tracking, 0)
			checkin = frappe.get_doc({"doctype": "Employee Checkin", "latitude": 12.97, "longitude": 77.59})
			docs._strip_gated_fields(checkin)
			self.assertIsNone(checkin.latitude)
			self.assertIsNone(checkin.longitude)


class TestScenarios11To20(ScenarioCase):
	def hr_trial(self, status, ends_on, **kw):
		return [fx.trial("hr", "professional", ends_on, "free", status=status, **kw)]

	def test_s11_a_free_client_trials_payroll_then_returns(self):
		"""Scenario 11: back to Free, the earliest 10 stay; the trial's payroll can finish; B6/B7/B9."""
		ends_on = add_days(nowdate(), -1)
		until = add_days(nowdate(), 6)
		names = [lf.employee() for _ in range(2)]
		cap = lf.base("hr") - 2
		p = fx.plan(hr="free", caps={"hr": cap}, trials=self.hr_trial("ended", ends_on, frozen_count=2),
		            payroll_finish_until=until)
		with fx.set_plan(p):
			reconcile()
			self.assertEqual([frappe.db.get_value("Employee", n, "status") for n in names], ["Inactive"] * 2)
			self.assertEqual(lf.base("hr"), cap)
			slip = frappe.get_doc({"doctype": "Salary Slip", "end_date": ends_on})
			self.assertTrue(payroll.trial_window_allows(slip))
			self.assertFalse(refused(lambda: docs._refuse_if_feature_off(slip)))
			later = frappe.get_doc({"doctype": "Salary Slip", "end_date": add_days(ends_on, 30)})
			self.assertTrue(refused(lambda: docs._refuse_if_feature_off(later)))
			self.assertIn("B9", codes(CLIENT))
		# during the trial the site is on the trial plan; the row carries the cap it falls back to
		active = fx.plan(hr="professional", trials=[{**self.hr_trial("active", add_days(nowdate(), 5))[0],
		                                             "notice_due": True, "hard_cap": lf.base("hr") - 1}])
		with fx.set_plan(active):
			self.assertTrue({"B6", "B7"} <= set(codes(CLIENT)))

	def test_s12_the_same_client_converts(self):
		"""Scenario 12: on conversion all employees stay active."""
		names = [lf.employee() for _ in range(4)]
		p = fx.plan(hr="professional", trials=self.hr_trial("converted", nowdate()))
		with fx.set_plan(p):
			done = reconcile()
		self.assertEqual(done["frozen"], {})
		self.assertTrue(all(frappe.db.get_value("Employee", n, "status") == "Active" for n in names))

	def test_s13_an_hr_client_trials_helpdesk(self):
		"""Scenario 13: Helpdesk trial ends on Free, 2 agents stay, the rest off, tickets kept."""
		names = [lf.agent(f"wp8-s13-{i}@example.com") for i in range(5)]
		tickets = frappe.db.count("HD Ticket")
		cap = lf.base("helpdesk") - 3
		trials = [fx.trial("helpdesk", "professional", nowdate(), "free", status="ended")]
		with fx.set_plan(fx.plan(hr="starter", helpdesk="free", caps={"helpdesk": cap}, trials=trials)):
			done = reconcile()
		self.assertEqual(done["frozen"]["helpdesk"], 3)
		self.assertEqual([frappe.db.get_value("HD Agent", n, "is_active") for n in names], [1, 1, 0, 0, 0])
		self.assertEqual(frappe.db.count("HD Ticket"), tickets)

	def test_s14_a_trial_asked_for_while_unpaid(self):
		"""Scenario 14: our ERP refuses the trial (T2, WP4). On the site: nothing appears, the
		unpaid state stands, and no trial banner shows."""
		with fx.set_plan(fx.plan(hr="free", state="grace",
		                         subscription={"due_date": nowdate(), "grace_end": add_days(nowdate(), 15)})):
			self.assertEqual(checks.trials(), [])
			self.assertFalse(checks.has_feature("payroll.core"))
			shown = codes(CLIENT)
			self.assertIn("B4", shown)
			self.assertFalse({"B6", "B7", "B9"} & set(shown))

	def test_s15_hidden_and_locked(self):
		"""Scenario 15: Manufacturing hidden everywhere, direct URL refused; Payroll locked for admin only."""
		with fx.set_plan(fx.plan(hr="starter")):
			self.assertEqual(navigation.visibility("mfg.core", is_admin=True), navigation.HIDDEN)
			self.assertTrue(refused(url("/api/resource/Work Order")))
			self.assertTrue(refused(gate("Work Order")))
			self.assertEqual(navigation.visibility("payroll.core", is_admin=True), navigation.LOCKED)
			self.assertEqual(navigation.visibility("payroll.core", is_admin=False), navigation.HIDDEN)

	def test_s16_helpdesk_and_crm_with_nothing_to_install(self):
		"""Scenario 16: Free works on day one; Starter works after the plan changes, no install."""
		with fx.set_plan(fx.plan(helpdesk="free", crm="free")):
			self.assertTrue(checks.has_feature("helpdesk.core"))
			self.assertTrue(checks.has_feature("crm.core"))
			self.assertFalse(checks.has_feature("helpdesk.assignment"))
		with fx.set_plan(fx.plan(helpdesk="starter", crm="starter")):
			for key in ("helpdesk.assignment", "helpdesk.reports", "crm.assignment", "crm.erp_link"):
				self.assertTrue(checks.has_feature(key), key)

	def test_s17_company_admin_and_paid_seats(self):
		"""Scenario 17: the Company Admin has no seat role until given one; staff not listed."""
		admin = lf.user("wp8-s17-admin@example.com")
		with fx.set_plan(fx.plan(hr="starter", crm="starter")):
			company_admin.make_company_admin(admin)
			roles = set(frappe.get_roles(admin))
			self.assertFalse(roles & {"Agent", "Agent Manager", "CRM Agent"})
			self.assertNotIn(admin, counters.crm_seat_users())
			frappe.get_doc("User", admin).add_roles("CRM Agent")
			self.assertIn(admin, counters.crm_seat_users())
			self.assertTrue(frappe.db.exists("Ticktix Seat Event", {"subject": admin, "meter_key": "crm.users",
			                                                         "action": "Activate"}))
		staff = lf.user("wp8-s17-staff@example.com", roles=("CRM Agent",))
		with mock.patch.object(checks, "staff_user_ids", return_value={staff}):
			cache.clear()
			self.assertIn(staff, staff_lists.staff_user_names())
			self.assertNotIn(staff, counters.crm_seat_users())

	def test_s18_staff_sign_in_and_a_leaver(self):
		"""Scenario 18: WP1 S1–S6 as one story: on the list signs in; off the list is refused,
		disabled and signed out, never deleted."""
		from frappe_ticktix.tests.plan_restrictions import test_staff

		suite = unittest.TestSuite()
		for name in ("test_s1_ticktix_org_on_the_list_in_dates_signs_in",
		             "test_s3_a_subject_not_on_the_list_is_refused_and_reported",
		             "test_s4_a_row_past_its_valid_until_is_refused",
		             "test_s5_a_staff_list_five_hours_old_is_refused",
		             "test_s4_s6_removed_from_the_list_disables_and_signs_out_never_deletes"):
			for case in test_staff.__dict__.values():
				if isinstance(case, type) and issubclass(case, unittest.TestCase) and hasattr(case, name):
					suite.addTest(case(name))
		self.assertEqual(suite.countTestCases(), 5)
		classes = {type(t) for t in suite}
		for cls in classes:
			cls.setUpClass()
		try:
			result = unittest.TestResult()
			suite.run(result)
		finally:
			for cls in classes:
				cls.tearDownClass()
		self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

	def test_s19_over_the_cap_after_a_downgrade_to_free(self):
		"""Scenario 19: agents off, CRM role removed, assets frozen, none counted; reactivation refused."""
		agents = [lf.agent(f"wp8-s19-a{i}@example.com") for i in range(3)]
		crm = [lf.crm_agent(f"wp8-s19-c{i}@example.com") for i in range(2)]
		assets = [lf.asset(f"WP8-S19-{i}") for i in range(2)]
		limits = {"helpdesk": lf.base("helpdesk") - 1, "crm": lf.base("crm") - 1, "asset": lf.base("asset") - 1}
		with fx.set_plan(fx.plan(helpdesk="free", crm="free", asset="free", caps=limits)):
			reconcile()
			self.assertEqual(frappe.db.get_value("HD Agent", agents[-1], "is_active"), 0)
			self.assertNotIn("CRM Agent", frappe.get_roles(crm[-1]))
			self.assertIn("Sales User", frappe.get_roles(crm[-1]))
			self.assertEqual(frappe.db.get_value("Asset", assets[-1], "ticktix_plan_frozen"), 1)
			self.assertEqual(lf.base("helpdesk"), limits["helpdesk"])
			self.assertEqual(lf.base("asset"), limits["asset"])
			with lf.refusals():
				doc = frappe.get_doc("HD Agent", agents[-1])
				doc.is_active = 1
				self.assertTrue(refused(lambda: doc.save(ignore_permissions=True)))

	def test_s20_read_only_and_paused(self):
		"""Scenario 20: inbound kept, check-in works, manual lead refused (M7), automations paused,
		suspended blocks sign-in."""
		with fx.set_plan(fx.plan(helpdesk="free", crm="free", hr="workforce", state="read_only")):
			actors.set_job_context(method=actors.EMAIL_PULL_JOB)
			guard.check_write(frappe.get_doc({"doctype": "HD Ticket", "subject": "mail"}), "before_insert")
			actors.set_job_context()
			frappe.set_user("Guest")
			with mock.patch.object(actors, "inbound_context", return_value="web_form"):
				guard.check_write(frappe.get_doc({"doctype": "CRM Lead", "first_name": "web"}), "before_insert")
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			guard.check_write(frappe.get_doc({"doctype": "Employee Checkin", "employee": "X"}), "before_insert")
			frappe.local.ticktix_inbound = None
			with self.assertRaises(frappe.PermissionError) as m7:
				guard.check_write(frappe.get_doc({"doctype": "CRM Lead", "first_name": "hand"}), "before_insert")
			self.assertIn(messages.render("M7"), str(m7.exception))
			with self.assertRaises(frappe.PermissionError):
				guard.check_write(frappe.get_doc({"doctype": "Live GEO Tracking"}), "before_insert")
			automations.pause("read_only")
			if frappe.db.exists("Scheduled Job Type", {"method": automations.DEPRECIATION}):
				self.assertEqual(
					frappe.db.get_value("Scheduled Job Type", {"method": automations.DEPRECIATION}, "stopped"), 1
				)
		with fx.set_plan(fx.plan(helpdesk="free", state="suspended")), mock.patch("frappe.sessions.clear_sessions"):
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			frappe.local.request = frappe._dict(path="/app", method="GET")
			with self.assertRaises(HTTPException):  # a real 302 (browser check)
				suspended.check_request()


class TestScenarios21To29(ScenarioCase):
	def test_s21_the_hr_app_on_free(self):
		"""Scenario 21: check-in and leave allowed; profile, attendance and comp-off requests refused."""
		with fx.set_plan(fx.plan(hr="free")):
			self.assertFalse(refused(gate("Employee Checkin")))
			self.assertFalse(refused(gate("Leave Application")))
			with mock.patch.object(write_guards.frappe, "get_roles", return_value=["Employee"]):
				for doctype in ("Attendance Request", "Compensatory Leave Request"):
					self.assertTrue(refused(lambda: write_guards.self_service(frappe._dict(doctype=doctype))), doctype)
				me = frappe._dict(doctype="Employee", user_id=frappe.session.user, is_new=lambda: False)
				self.assertTrue(refused(lambda: write_guards.self_service_profile(me)))
			self.assertIn("salary-slip", frontend.mobile_app_views()["withheld"])

	def test_s22_a_limit_for_one_company(self):
		"""Scenario 22: Company A's ceiling refuses there; Company B is fine."""
		limits = {"hr.employees": [fx.limit(lf.base("hr", A), company=A)]}
		with fx.set_plan(fx.plan(hr="professional", limits=limits)), lf.refusals():
			with self.assertRaises(caps.PlanRefusal):
				new_employee(A).insert(ignore_permissions=True)
			new_employee(B).insert(ignore_permissions=True)

	def test_s23_a_uk_client_one_lifecycle_per_site(self):
		"""Scenario 23: the site follows the single state in the payload, whatever the currency."""
		invoice = {"number": "ACC-SINV-2026-00099", "amount": 120, "currency": "GBP"}
		for state, read_only in (("active", False), ("grace", False), ("read_only", True)):
			with self.subTest(state=state), fx.set_plan(fx.plan(hr="starter", state=state,
			                                                    subscription={"invoice": invoice})):
				self.assertEqual(checks.subscription_state(), state)
				self.assertEqual(checks.is_read_only(), read_only)

	def test_s24_integrations(self):
		"""Scenario 24: no API keys on Free; keys on Starter; API slowed over the limit, the desk
		never; browser scripts refused."""
		user = frappe.get_doc({"doctype": "User", "email": "wp8-s24@example.com", "first_name": "Api", "api_key": "k"})
		with fx.set_plan(fx.plan(hr="free")):
			self.assertTrue(refused(lambda: write_guards.api_key(user)))
		limits = {"platform.api_calls_per_hour": fx.limit(1)}
		frappe.local.response_headers = {}
		from datetime import datetime

		frappe.cache.delete_value(api_limit.counter_key(datetime.now()))
		try:
			with fx.set_plan(fx.plan(hr="starter", limits=limits)):
				write_guards.api_key(user)
				self.assertFalse(refused(gate("Webhook")))
				frappe.local.request = frappe._dict(path="/api/method/x", headers={"Authorization": "token a:b"})
				api_limit.check()
				with self.assertRaises(frappe.TooManyRequestsError):
					api_limit.check()
				frappe.local.request = frappe._dict(path="/api/method/x", headers={})
				self.assertEqual(api_limit.request_kind(), "session")
				api_limit.check()
				self.assertTrue(refused(gate("Client Script")))
		finally:
			frappe.cache.delete_value(api_limit.counter_key(datetime.now()))

	def test_s25_storage(self):
		"""Scenario 25: warn at 80%, refuse at 100% (M6), the database not counted; paid never blocked."""
		with fx.set_plan(fx.plan(hr="free", limits={"platform.storage_gb": {"value": 0.5, "behaviour": "hard",
		                                                                    "warn_at_pct": 80}})):
			with mock.patch.object(counters, "count", return_value=0.4):
				self.assertEqual(thresholds.kinds(thresholds.status("platform.storage_gb")), ["pct80"])
			with lf.refusals(), mock.patch.object(storage, "used_bytes", return_value=int(0.5 * GB)), \
				self.assertRaises(caps.PlanRefusal) as m6:
				storage.before_write_file(file_size=10)
			self.assertEqual(str(m6.exception).strip(), messages.render("M6"))
		with mock.patch.object(counters, "file_bytes", return_value=GB // 4), \
			mock.patch.object(counters, "database_bytes", return_value=50 * GB):
			self.assertAlmostEqual(counters.platform_storage_gb(), 0.25, places=2)
		with fx.set_plan(fx.plan(hr="starter", limits={"platform.storage_gb": {"value": None,
		                                                                       "behaviour": "unlimited"}})), \
			mock.patch.object(storage, "used_bytes", return_value=30 * GB):
			storage.before_write_file(file_size=GB)

	def test_s26_a_ticket_at_a_work_site(self):
		"""Scenario 26: the panel shows on Helpdesk Professional with HR; never to the customer;
		not on Starter."""
		from frappe_ticktix.plugins.work_site import on_duty, ticket

		self.assertEqual(frappe.get_meta("HD Ticket").get_field("about_employee").permlevel, 8)
		self.assertTrue(frappe.get_meta("HD Ticket").get_field("work_site"))
		with fx.set_plan(fx.plan(helpdesk="professional", hr="starter")):
			self.assertTrue(on_duty.staff_panel_allowed())
			self.assertTrue(checks.has_feature("helpdesk.core"))
			with mock.patch.object(ticket, "is_agent", return_value=False), \
				mock.patch("frappe.has_permission", return_value=True), self.assertRaises(frappe.PermissionError):
				on_duty.get_on_duty("x")
		with fx.set_plan(fx.plan(helpdesk="starter", hr="workforce")):
			self.assertFalse(on_duty.staff_panel_allowed())
		with fx.set_plan(fx.plan(helpdesk="professional")):
			self.assertFalse(on_duty.staff_panel_allowed())

	def test_s27_tier_gates(self):
		"""Scenario 27: CRM rules on Starter not Free; territories locked on Starter; a second
		team refused on Helpdesk Starter."""
		rule = frappe.get_doc({"doctype": "Assignment Rule", "document_type": "CRM Lead", "disabled": 0})
		with fx.set_plan(fx.plan(crm="free")):
			write_guards.assignment_rule(rule)
		self.assertEqual(rule.disabled, 1)
		rule.disabled = 0
		with fx.set_plan(fx.plan(crm="starter")):
			write_guards.assignment_rule(rule)
			self.assertEqual(rule.disabled, 0)
			self.assertTrue(refused(gate("CRM Territory")))
			self.assertEqual(navigation.visibility("crm.territories", is_admin=True), navigation.LOCKED)
		team = frappe.get_doc({"doctype": "HD Team", "team_name": "WP8 Second", "disabled": 0})
		with mock.patch.object(write_guards.frappe.db, "count", return_value=1):
			with fx.set_plan(fx.plan(helpdesk="starter")):
				self.assertTrue(refused(lambda: write_guards.hd_team(team)))
			with fx.set_plan(fx.plan(helpdesk="professional")):
				write_guards.hd_team(team)

	def test_s28_moving_down_a_paid_tier(self):
		"""Scenario 28: 30-day repair window; team restriction off; stage list read-only."""
		repair = frappe.get_doc({"doctype": "Asset Repair", "asset": "WP8", "repair_status": "Pending",
		                         "docstatus": 0, "company": A})
		repair.name = "WP8-S28-R1"
		repair.db_insert()
		frappe.db.set_single_value("HD Settings", "restrict_tickets_by_agent_group", 1)
		with fx.set_plan(fx.plan(asset="professional", helpdesk="starter", crm="starter")):
			downgrade.capture()
			downgrade.apply_feature_states()
			doc = frappe.get_doc("Asset Repair", repair.name)
			self.assertTrue(downgrade.repair_window_allows(doc, "write"))
			self.assertFalse(downgrade.repair_window_allows(doc, "create"))
			with mock.patch("frappe_ticktix.plugins.limits.downgrade.nowdate", return_value=add_days(nowdate(), 31)):
				self.assertFalse(downgrade.repair_window_allows(doc, "write"))
			self.assertEqual(frappe.db.get_single_value("HD Settings", "restrict_tickets_by_agent_group"), 0)
			self.assertFalse(checks.has_feature("crm.custom_pipeline"))
			self.assertTrue(refused(gate("CRM Deal Status")))

	def test_s29_two_trials_at_once(self):
		"""Scenario 29: two trials in the payload are handled together."""
		trials = [
			fx.trial("hr", "professional", add_days(nowdate(), 5), "free", notice_due=True, hard_cap=10),
			fx.trial("helpdesk", "professional", add_days(nowdate(), 9), "starter", notice_due=True),
		]
		with fx.set_plan(fx.plan(hr="professional", helpdesk="professional", trials=trials)):
			self.assertEqual({t["product"] for t in checks.trials(status="active")}, {"hr", "helpdesk"})
			self.assertTrue(checks.has_feature("payroll.core"))
			self.assertTrue(checks.has_feature("helpdesk.teams"))
			frappe.set_user(CLIENT)
			shown = [b for b in banners.compute(CLIENT) if b["code"] == "B6"]
			self.assertEqual(len(shown), 2, "one trial banner per trial")
			self.assertEqual(freeze._cap_ahead("hr")[0], 10)
