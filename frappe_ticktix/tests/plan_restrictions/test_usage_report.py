"""WP3 usage report and thresholds: U-29 to U-37 (wp3-meters.md §12). Our ERP is a stub."""

from __future__ import annotations

from unittest import mock

import frappe
from frappe.utils import add_days, getdate, nowdate

from frappe_ticktix.plugins.entitlements import audit, cache
from frappe_ticktix.plugins.entitlements.meters import counters, reporter, snapshot, thresholds
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.tests.plan_restrictions import meter_fixtures as fx
from frappe_ticktix.tests.plan_restrictions.meter_fixtures import A, B, MeterTestCase

BODY_FIELDS = {
	"schema_version", "plan_ref", "from", "to", "readings", "events", "last_client_login",
	"app_version", "refused_actions", "notices",
}


class ErpStub:
	"""Stores each (date, key, company) once, like ``Ticktix Usage Reading``."""

	def __init__(self, fail_first=False):
		self.fail_first = fail_first
		self.calls = 0
		self.stored = {}

	def __call__(self, payload):
		self.calls += 1
		if self.fail_first and self.calls == 1:
			raise ConnectionError("our ERP is down")
		for r in payload["readings"]:
			self.stored[(r["date"], r["key"], r["company"])] = r["value"]


class ReportTestCase(MeterTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Ticktix Usage Snapshot", {"reading_date": ("between", ["2024-03-01", "2024-03-31"])})
		snapshot.upsert("2024-03-05", "hr.employees", "", 7, members=["E1"])
		snapshot.upsert("2024-03-05", "hr.employees", A, 5)
		snapshot.upsert("2024-03-06", "asset.count", "", 3)


class TestBody(ReportTestCase):
	def test_u29_body_fields_and_no_names(self):
		client = fx.user("wp3-client@example.com")
		frappe.db.set_value("User", client, "last_login", "2024-03-06 10:00:00")
		frappe.db.set_value("User", "Administrator", "last_login", "2030-01-01 00:00:00")
		body = reporter.build_body("2024-03-01", "2024-03-07")
		self.assertEqual(set(body), BODY_FIELDS)
		totals = [r for r in body["readings"] if r["key"] == "hr.employees" and r["company"] == ""]
		self.assertEqual(totals[0]["value"], 7)
		self.assertNotIn("members", frappe.as_json(body))
		self.assertNotIn("E1", frappe.as_json(body["readings"]))
		self.assertFalse(body["last_client_login"].startswith("2030"))
		self.assertEqual({e["key"] for e in body["events"]}, {"helpdesk.agents", "crm.users"})

	def test_u31_refused_actions_summary(self):
		audit.drain()
		for user in ("wp3-r1@example.com", "wp3-r1@example.com", "wp3-r2@example.com"):
			fx.user(user)
			frappe.set_user(user)
			audit.record_refusal(audit.REFUSAL_FEATURE, "hr.live_tracking")
		frappe.set_user("Administrator")
		rows = [r for r in audit.drain()["refused_actions"] if r["key"] == "hr.live_tracking"]
		self.assertEqual((rows[0]["count"], rows[0]["users"]), (3, 2))


class TestSending(ReportTestCase):
	def test_u30_failed_then_retried_once_stored(self):
		erp = ErpStub(fail_first=True)
		with mock.patch.object(reporter, "_provisioned", return_value=True), mock.patch.object(reporter, "_post", erp):
			self.assertFalse(reporter.send_usage_report("2024-03-01", "2024-03-31", "weekly"))
			unreported = frappe.get_all(
				"Ticktix Usage Snapshot",
				filters={"reading_date": ("between", ["2024-03-01", "2024-03-31"]), "reported_at": ("is", "not set")},
			)
			self.assertEqual(len(unreported), 3)
			self.assertTrue(reporter.send_usage_report("2024-03-01", "2024-03-31", "retry"))
			self.assertTrue(reporter.send_usage_report("2024-03-01", "2024-03-31", "month_end"))
		self.assertEqual(len(erp.stored), 3)
		self.assertEqual(
			frappe.db.count(
				"Ticktix Usage Snapshot",
				{"reading_date": ("between", ["2024-03-01", "2024-03-31"]), "reported_at": ("is", "set")},
			),
			3,
		)

	def test_rerun_of_a_day_overwrites(self):
		snapshot.upsert("2024-03-05", "hr.employees", "", 8)
		rows = frappe.get_all(
			"Ticktix Usage Snapshot",
			filters={"reading_date": "2024-03-05", "meter_key": "hr.employees", "company": ""},
			fields=["value", "members"],
		)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0].value, 8)
		self.assertIn("E1", rows[0].members)  # a reading without members keeps the stored list

	def test_u37_read_only_site_still_meters_and_reports(self):
		erp = ErpStub()
		with helpers.use_plan(helpers.hr_free(state="read_only")):
			self.assertGreater(snapshot.write_day(add_days(nowdate(), -1)), 0)
			with mock.patch.object(reporter, "_provisioned", return_value=True), mock.patch.object(reporter, "_post", erp):
				self.assertTrue(reporter.weekly_report_job())

	def test_u36_three_days_missed(self):
		yesterday = getdate(add_days(nowdate(), -1))
		frappe.db.delete("Ticktix Usage Snapshot", {"reading_date": (">=", add_days(yesterday, -10))})
		snapshot.upsert(add_days(yesterday, -3), "asset.count", "", 0)
		with mock.patch.object(thresholds, "evaluate"):
			snapshot.daily_snapshot_job()
		sources = dict(
			frappe.get_all(
				"Ticktix Usage Snapshot",
				filters={"meter_key": "asset.count", "company": "", "reading_date": (">", add_days(yesterday, -3))},
				fields=["reading_date", "source"],
				as_list=True,
			)
		)
		self.assertEqual(
			sources,
			{getdate(add_days(yesterday, -2)): "Backfill", getdate(add_days(yesterday, -1)): "Backfill", yesterday: "Daily"},
		)
		backfilled = frappe.db.get_value(
			"Ticktix Usage Snapshot", {"meter_key": "asset.count", "company": "", "reading_date": add_days(yesterday, -2)}, "value"
		)
		self.assertEqual(backfilled, counters.asset_count())


class TestThresholds(MeterTestCase):
	def setUp(self):
		super().setUp()
		frappe.cache.delete_value(thresholds.NOTICES)

	def tearDown(self):
		frappe.cache.delete_value(thresholds.NOTICES)
		super().tearDown()

	def _assets_professional(self):
		plan = helpers.hr_free()
		plan.payload["products"]["asset"] = {"plan": "professional", "plan_label": "Professional", "meter": "asset.count", "included": 250}
		return plan

	def test_u32_new_block_once(self):
		with helpers.use_plan(self._assets_professional()), mock.patch.object(thresholds, "_enqueue_report") as report:
			with mock.patch.object(counters, "count", return_value=348.0):
				first = thresholds.evaluate_key("asset.count")
			with mock.patch.object(counters, "count", return_value=352.0):
				second = thresholds.evaluate_key("asset.count")
				third = thresholds.evaluate_key("asset.count")
		self.assertIn(("block", 1), [(n["kind"], n["blocks"]) for n in first])
		self.assertEqual([(n["kind"], n["blocks"]) for n in second], [("block", 2)])
		self.assertEqual(third, [])
		self.assertEqual(report.call_count, 2)

	def test_u33_free_employees_80_then_100(self):
		with helpers.use_plan(helpers.hr_free()), mock.patch.object(thresholds, "_enqueue_report"):
			with mock.patch.object(counters, "count", return_value=8.0):
				self.assertEqual([n["kind"] for n in thresholds.evaluate_key("hr.employees")], ["pct80"])
			with mock.patch.object(counters, "count", return_value=10.0):
				self.assertEqual([n["kind"] for n in thresholds.evaluate_key("hr.employees")], ["pct100"])

	def test_u34_storage(self):
		with helpers.use_plan(
			helpers.hr_free(limits={"platform.storage_gb": {"value": 0.5, "behaviour": "hard", "warn_at_pct": 80}})
		), mock.patch.object(counters, "count", return_value=0.4):
			state = thresholds.status("platform.storage_gb")
			self.assertEqual(thresholds.kinds(state), ["pct80"])
		with helpers.use_plan(
			helpers.hr_free(limits={"platform.storage_gb": {"value": None, "behaviour": "unlimited"}})
		), mock.patch.object(counters, "count", return_value=30.0):
			state = thresholds.status("platform.storage_gb")
			self.assertEqual((thresholds.kinds(state), state.value), ([], 30.0))

	def test_u35_per_company_limit(self):
		plan = helpers.hr_free()
		plan.payload["limits"]["hr.employees"] = [{"value": 500, "behaviour": "hard", "company": A}]
		with helpers.use_plan(plan):
			self.assertEqual(thresholds.status("hr.employees", A).limit, 500)
			self.assertIsNone(thresholds.status("hr.employees", B).limit)
