"""WP3 seats: U-19 to U-28 (wp3-meters.md §12)."""

from __future__ import annotations

from unittest import mock

import frappe

from frappe_ticktix.plugins.entitlements import cache, checks, registry
from frappe_ticktix.plugins.entitlements.meters import common, counters, seats
from frappe_ticktix.tests.plan_restrictions import meter_fixtures as fx
from frappe_ticktix.tests.plan_restrictions.meter_fixtures import MeterTestCase

EVENT = "Ticktix Seat Event"


def events(key, user):
	return frappe.get_all(
		EVENT,
		filters={"meter_key": key, "subject": user},
		fields=["action", "source"],
		order_by="occurred_at asc, creation asc",
	)


class TestSeatEvents(MeterTestCase):
	def setUp(self):
		super().setUp()
		if not common.table_exists("HD Agent"):
			self.skipTest("Helpdesk not installed")

	def test_u19_hd_agent_on_then_off(self):
		user = fx.user("wp3-agent@example.com")
		agent = frappe.get_doc({"doctype": "HD Agent", "user": user, "agent_name": "A", "is_active": 1}).insert(
			ignore_permissions=True
		)
		agent.is_active = 0
		agent.save(ignore_permissions=True)
		rows = events("helpdesk.agents", user)
		self.assertEqual([r.action for r in rows], ["Activate", "Deactivate"])
		self.assertEqual(rows[-1].source, "HD Agent")

	def test_u20_role_without_record_then_inactive_record(self):
		user = fx.user("wp3-role-agent@example.com", roles=["Agent"])
		self.assertEqual([r.action for r in events("helpdesk.agents", user)], ["Activate"])
		frappe.get_doc({"doctype": "HD Agent", "user": user, "agent_name": "B", "is_active": 0}).insert(
			ignore_permissions=True
		)
		self.assertEqual([r.action for r in events("helpdesk.agents", user)], ["Activate", "Deactivate"])

	def test_u21_crm_role_removed(self):
		user = fx.user("wp3-crm@example.com", roles=[counters.CRM_BILLED_ROLE])
		if not counters.crm_seat_users():
			self.skipTest("CRM not installed")
		frappe.get_doc("User", user).remove_roles(counters.CRM_BILLED_ROLE)
		self.assertEqual([r.action for r in events("crm.users", user)], ["Activate", "Deactivate"])

	def test_u22_role_rows_deleted_directly_reconcile_closes(self):
		user = fx.user("wp3-direct@example.com", roles=["Agent"])
		frappe.db.delete("Has Role", {"parent": user, "role": "Agent"})
		seats.reconcile()
		self.assertEqual([r.action for r in events("helpdesk.agents", user)], ["Activate", "Deactivate"])
		self.assertEqual(events("helpdesk.agents", user)[-1].source, "Reconcile")

	def test_u23_twice_writes_once(self):
		user = fx.user("wp3-twice@example.com", roles=["Agent"])
		seats.recheck(user, "User")
		seats.recheck(user, "User")
		seats.reconcile()
		self.assertEqual(seats.reconcile(), 0)
		self.assertEqual(len(events("helpdesk.agents", user)), 1)

	def test_u26_staff_never_a_seat(self):
		staff = "wp3-staff-agent@example.com"
		with mock.patch("frappe_ticktix.plugins.entitlements.checks.staff_user_ids", return_value={staff}):
			cache.clear()
			fx.user(staff, roles=["Agent"])
			self.assertEqual(events("helpdesk.agents", staff), [])
			self.assertNotIn(staff, counters.agent_seat_users())


class TestPeak(MeterTestCase):
	KEY = "crm.users"

	def _users(self, n, prefix):
		return [f"{prefix}{i}@example.com" for i in range(n)]

	def _season(self, off_at):
		base, extra = self._users(4, "base"), self._users(5, "extra")
		for u in base:
			fx.seat_event(self.KEY, u, "Activate", "2023-11-01 09:00:00")
		for u in extra:
			fx.seat_event(self.KEY, u, "Activate", "2023-12-03 09:00:00")
			fx.seat_event(self.KEY, u, "Deactivate", off_at)
		dec = seats.peak(self.KEY, *common.month_bounds("2023-12-01"))[0]
		jan = seats.peak(self.KEY, *common.month_bounds("2024-01-01"))[0]
		return dec, jan

	def test_u24a_seasonal_switched_off_in_december(self):
		self.assertEqual(self._season("2023-12-31 18:00:00"), (9, 4))

	def test_u24b_seasonal_switched_off_on_2_january(self):
		self.assertEqual(self._season("2024-01-02 18:00:00"), (9, 9))

	def test_u25_swap_at_the_same_moment(self):
		fx.seat_event(self.KEY, "a@example.com", "Activate", "2023-10-01 09:00:00")
		fx.seat_event(self.KEY, "b@example.com", "Activate", "2023-10-10 12:00:00")
		fx.seat_event(self.KEY, "a@example.com", "Deactivate", "2023-10-10 12:00:00")
		self.assertEqual(seats.peak(self.KEY, *common.month_bounds("2023-10-01"))[0], 1)

	def test_u27_baseline_then_old_events_deleted(self):
		for u in self._users(3, "keep"):
			fx.seat_event(self.KEY, u, "Activate", "2023-10-05 09:00:00")
		fx.seat_event(self.KEY, "late@example.com", "Activate", "2023-11-10 09:00:00")
		jan_start, jan_end = common.month_bounds("2023-11-01")
		before = seats.peak(self.KEY, jan_start, jan_end)
		seats.month_start_baseline(jan_start)
		frappe.db.delete(EVENT, {"meter_key": self.KEY, "occurred_at": ("<", jan_start)})
		self.assertEqual(seats.peak(self.KEY, jan_start, jan_end)[0], before[0])
		self.assertEqual(before[0], 4)


class TestRegistry(MeterTestCase):
	def test_u28_every_meter_key_registered_and_counted(self):
		self.assertEqual(set(common.METER_KEYS), {m.key for m in registry.METERS})
		for key in common.METER_KEYS:
			with self.subTest(key=key):
				self.assertIsInstance(checks.current_usage(key), float)

	def test_client_cannot_write_either_doctype(self):
		from frappe_ticktix.plugins.entitlements.access_log import log_has_permission

		for ptype in ("create", "write", "delete"):
			self.assertFalse(log_has_permission(None, ptype))
		hooks = frappe.get_hooks("has_permission")
		for doctype in ("Ticktix Usage Snapshot", "Ticktix Seat Event"):
			self.assertIn("frappe_ticktix.plugins.entitlements.access_log.log_has_permission", hooks.get(doctype, []))
