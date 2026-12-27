"""WP8 §2: the harness itself (fixtures.py) and the stub of our ERP (erp_stub.py)."""

from __future__ import annotations

import importlib.util
from unittest import mock

import frappe

from frappe_ticktix.plugins.entitlements import plan as plan_module, registry
from frappe_ticktix.tests.plan_restrictions import erp_stub, fixtures as fx
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf


class TestHarness(lf.TestCase):
	def test_every_plan_feature_is_a_registry_key(self):
		for product, tiers in fx.PLAN_FEATURES.items():
			for tier, adds in tiers:
				for key in adds:
					self.assertIn(key, registry.FEATURES_BY_KEY, f"{product} {tier}: {key}")

	def test_plan_features_match_our_erp(self):
		"""One copy of BRD §7: when our ERP's app is on the bench, the two must agree."""
		if not importlib.util.find_spec("ticktix_control"):
			self.skipTest("ticktix_control is not on this bench")
		from ticktix_control import seed

		mine = {p: [(t, sorted(a)) for t, a in tiers] for p, tiers in fx.PLAN_FEATURES.items()}
		theirs = {p: [(t, sorted(a)) for t, _l, a in tiers] for p, tiers in seed.TIERS.items()}
		self.assertEqual(mine, theirs)
		for (product, tier), size in fx.SIZES.items():
			for k, v in size.items():
				self.assertEqual(seed.SIZES[(product, tier)][k], v, f"{product} {tier} {k}")

	def test_tiers_include_the_tiers_before(self):
		pro = set(fx.tier_features("hr", "professional"))
		self.assertTrue(set(fx.tier_features("hr", "starter")) <= pro)
		self.assertIn("payroll.core", pro)
		self.assertNotIn("payroll.core", fx.tier_features("hr", "free"))


class TestErpStub(lf.TestCase):
	def tearDown(self):
		plan_module.invalidate()
		super().tearDown()

	def payload(self):
		return fx.plan(hr="starter").payload

	def test_ok_fetch_uses_the_signed_reply(self):
		with erp_stub.erp(self.payload()) as stub, mock.patch.object(plan_module, "_write_file_cache"), \
			mock.patch.object(plan_module, "_on_change"), mock.patch("frappe_ticktix.plugins.entitlements.staff.enforce_staff"):
			result = plan_module.fetch()
		self.assertEqual(len(stub.sent("get_entitlements")), 1)
		self.assertTrue(result.provisioned)
		self.assertIn("hr.self_service", result.payload["features"])

	def test_failures_keep_the_cached_plan(self):
		for mode in ("timeout", "bad_signature", "schema_2"):
			with self.subTest(mode=mode), erp_stub.erp(self.payload(), mode=mode), mock.patch.object(
				plan_module, "_write_file_cache"
			) as write, mock.patch.object(plan_module, "_report_fetch_failure") as failed:
				plan_module.fetch()
			write.assert_not_called()
			failed.assert_called_once()

	def test_usage_history_and_reports_are_recorded(self):
		from frappe_ticktix.plugins.entitlements.client import post_signed

		with erp_stub.erp() as stub:
			history = post_signed("get_usage_history", {"months": 12})
			post_signed("report_usage", {"rows": []})
		self.assertEqual(len(history["months"]), 12)
		self.assertEqual(len(stub.sent("report_usage")), 1)
