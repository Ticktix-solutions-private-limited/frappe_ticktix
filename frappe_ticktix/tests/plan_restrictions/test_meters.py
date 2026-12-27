"""WP3 meters: U-1 to U-18 (wp3-meters.md §12)."""

from __future__ import annotations

from unittest import mock

import frappe

from frappe_ticktix.plugins.entitlements import cache
from frappe_ticktix.plugins.entitlements.meters import common, counters, employees, snapshot
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.tests.plan_restrictions import meter_fixtures as fx
from frappe_ticktix.tests.plan_restrictions.meter_fixtures import A, B, MeterTestCase

MARCH, APRIL = "2024-03-01", "2024-04-01"


def month(company, first_day):
	return snapshot.month_value("hr.employees", company, first_day)


class TestEmployees(MeterTestCase):
	def test_u1_hundred_ten_leavers_ten_joiners(self):
		"""D2 scaled down: 10 working, 2 of them leave in March, 2 join in March: 12."""
		for _ in range(8):
			fx.employee()
		for _ in range(2):
			fx.employee(status="Left", relieved="2024-03-15")
		for _ in range(2):
			fx.employee(joined="2024-03-10")
		self.assertEqual(month(A, MARCH), 12)
		self.assertEqual(month(A, APRIL), 10)

	def test_u2_u3_leaver_counts_in_march_not_april(self):
		name = fx.employee(status="Left", relieved="2024-03-03")
		# HR records the leaver late, on 10 April: still not counted in April (rule 3)
		fx.version(name, "2024-04-10 09:00:00", ("status", "Active", "Left"))
		self.assertEqual(month(A, MARCH), 1)
		self.assertEqual(month(A, APRIL), 0)

	def test_u4_active_for_a_few_hours_between_snapshots(self):
		name = fx.employee(status="Inactive")
		fx.version(name, "2024-03-14 10:00:00", ("status", "Inactive", "Active"))
		fx.version(name, "2024-03-14 17:00:00", ("status", "Active", "Inactive"))
		self.assertEqual(month(A, MARCH), 1)
		self.assertEqual(month(A, "2024-05-01"), 0)

	def test_u4_real_save_writes_the_version(self):
		name = fx.employee()
		doc = frappe.get_doc("Employee", name)
		doc.status = "Inactive"
		doc.save(ignore_permissions=True, ignore_version=False)
		self.assertTrue(frappe.db.exists("Version", {"ref_doctype": "Employee", "docname": name}))

	def test_u5_inactive_never_suspended_always(self):
		fx.employee(status="Inactive")
		fx.employee(status="Suspended")
		self.assertEqual(month(A, MARCH), 1)
		self.assertEqual(counters.employees_now(A), 1)

	def test_u6_transfer_with_a_new_id(self):
		old = fx.employee()
		# Employee Transfer with a new ID: the old record is set Left with db_set, no Version
		frappe.db.set_value("Employee", old, {"status": "Left", "relieving_date": "2024-03-15"})
		fx.employee(company=B, joined="2024-03-15")
		self.assertEqual(month(A, MARCH), 1)
		self.assertEqual(month(B, MARCH), 1)
		self.assertEqual(month(None, MARCH), 2)
		self.assertEqual(month(A, APRIL), 0)

	def test_u7_month_boundary(self):
		name = fx.employee(status="Inactive")
		fx.version(name, "2024-03-31 23:59:30", ("status", "Inactive", "Active"))
		fx.version(name, "2024-04-01 00:00:10", ("status", "Active", "Inactive"))
		self.assertEqual(month(A, MARCH), 1)
		self.assertEqual(month(A, APRIL), 1)
		self.assertEqual(employees.month_to_date(A, "2024-03-31"), 1)
		self.assertEqual(employees.month_to_date(A, "2024-04-01"), 1)

	def test_u8_move_between_companies(self):
		for _ in range(4):
			fx.employee(company=A)
		for _ in range(2):
			fx.employee(company=B)
		mover = fx.employee(company=B)
		fx.version(mover, "2024-03-12 11:00:00", ("company", A, B))
		self.assertEqual(month(A, MARCH), 5)
		self.assertEqual(month(B, MARCH), 3)
		self.assertEqual(month(None, MARCH), 7)

	def test_u9_staff_employee_never_counted(self):
		staff = fx.user("wp3-staff@example.com")
		fx.employee(user=staff)
		fx.employee()
		cache.clear()
		with mock.patch("frappe_ticktix.plugins.entitlements.checks.staff_user_ids", return_value={staff}):
			self.assertEqual(month(A, MARCH), 1)
			self.assertEqual(counters.employees_now(A), 1)

	def test_joining_after_the_month_does_not_count(self):
		fx.employee(joined="2024-04-02")
		self.assertEqual(month(A, MARCH), 0)
		self.assertEqual(month(A, APRIL), 1)


class TestAssets(MeterTestCase):
	def _asset(self, status, docstatus=0, quantity=1):
		return fx.insert_row("Asset", asset_name="M", company=A, status=status, docstatus=docstatus, asset_quantity=quantity)

	def test_u10_u11_u13_counted_statuses(self):
		before = counters.asset_count(A)
		for status, docstatus in (
			("Draft", 0), ("Draft", 0), ("Draft", 0), ("Work In Progress", 0), ("Work In Progress", 0),
			("Submitted", 1), ("Submitted", 1), ("Submitted", 1), ("Submitted", 1),
			("Sold", 1), ("Scrapped", 1), ("Capitalized", 1), ("Cancelled", 2),
		):
			self._asset(status, docstatus)
		grouped = self._asset("Submitted", 1, quantity=50)  # U-11: a grouped record counts once
		self.assertEqual(counters.asset_count(A) - before, 10)
		frappe.db.set_value("Asset", grouped, "status", "Scrapped")  # U-13: set by db_set
		self.assertEqual(counters.asset_count(A) - before, 9)

	def test_u12_frozen_asset_not_counted(self):
		if not frappe.get_meta("Asset").has_field("ticktix_plan_frozen"):
			self.skipTest("WP5 adds ticktix_plan_frozen")
		before = counters.asset_count(A)
		name = self._asset("Submitted", 1)
		frappe.db.set_value("Asset", name, "ticktix_plan_frozen", 1)
		self.assertEqual(counters.asset_count(A), before)


class TestStorage(MeterTestCase):
	def test_u14_each_stored_file_once_folders_never(self):
		before = counters.file_bytes()
		mb = 1024 * 1024
		fx.insert_row("File", file_name="a", file_url="/files/wp3-shared.bin", file_size=10 * mb, is_folder=0)
		fx.insert_row("File", file_name="b", file_url="/files/wp3-shared.bin", file_size=10 * mb, is_folder=0)
		fx.insert_row("File", file_name="c", file_url="/files/wp3-other.bin", file_size=5 * mb, is_folder=0)
		fx.insert_row("File", file_name="wp3dir", file_size=99 * mb, is_folder=1)
		self.assertEqual(counters.file_bytes() - before, 15 * mb)
		self.assertAlmostEqual(15 * mb / counters.BYTES_PER_GB, 0.0146, places=4)

	def test_u15_true_size_beats_the_form_value(self):
		content = b"x" * (200 * 1024)
		frappe.form_dict.file_size = 1
		try:
			doc = frappe.get_doc(
				{"doctype": "File", "file_name": "wp3-true-size.txt", "content": content, "is_private": 1}
			).insert(ignore_permissions=True)
		finally:
			frappe.form_dict.pop("file_size", None)
		self.assertEqual(frappe.db.get_value("File", doc.name, "file_size"), len(content))
		doc.delete(ignore_permissions=True)


class TestPeriodMeters(MeterTestCase):
	def test_u16_payslips(self):
		e1, e2, e3 = fx.employee(), fx.employee(), fx.employee()
		fx.insert_row("Salary Slip", employee=e1, company=A, end_date="2024-03-31", docstatus=1, start_date="2024-03-01", posting_date="2024-03-31")
		fx.insert_row("Salary Slip", employee=e1, company=B, end_date="2024-03-31", docstatus=1, start_date="2024-03-01", posting_date="2024-03-31")
		fx.insert_row("Salary Slip", employee=e2, company=A, end_date="2024-03-31", docstatus=0, start_date="2024-03-01", posting_date="2024-03-31")
		fx.insert_row("Salary Slip", employee=e3, company=A, end_date="2024-03-31", docstatus=2, start_date="2024-03-01", posting_date="2024-03-31")
		ms, me = common.month_bounds(MARCH)
		self.assertEqual(counters.payroll_processed(A, ms, me), 1)
		self.assertEqual(counters.payroll_processed(B, ms, me), 1)
		self.assertEqual(counters.payroll_processed(None, ms, me), 1)

	def test_u17_tickets_month_to_date(self):
		if not common.table_exists("HD Ticket"):
			self.skipTest("Helpdesk not installed")
		for day in range(1, 13):
			fx.insert_row("HD Ticket", subject="t", creation=f"2024-03-{day:02d} 10:00:00")
		for day in range(1, 4):
			fx.insert_row("HD Ticket", subject="t", creation=f"2024-04-{day:02d} 10:00:00")
		self.assertEqual(snapshot.reading("helpdesk.tickets", None, "2024-03-31")[0], 12)
		self.assertEqual(snapshot.reading("helpdesk.tickets", None, "2024-04-01")[0], 1)

	def test_u18_email_only_with_a_limit(self):
		for marker, redact in (("hello", 0), ("hello", 0), ("reset", 1), ('<table class="body-table auth-email">', 0)):
			fx.insert_row("Email Queue", status="Sent", message=marker, redact_message_after_send=redact, modified="2024-03-10 10:00:00")
		frappe.db.sql("update `tabEmail Queue` set modified = '2024-03-10 10:00:00' where creation >= now() - interval 1 minute")
		ms, me = common.month_bounds(MARCH)
		with helpers.use_plan(helpers.hr_free()):
			self.assertEqual(counters.emails(ms, me), 0)
			self.assertNotIn("email.outgoing", snapshot._keys_for_day(frappe.utils.getdate(), "Daily"))
		with helpers.use_plan(
			helpers.hr_free(limits={"email.outgoing_per_month": {"value": 1000, "behaviour": "soft"}})
		):
			self.assertEqual(counters.emails(ms, me), 2)
