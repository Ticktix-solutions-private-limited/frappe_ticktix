"""
The contract fields added in Session 1, Task 3 (schema_version stays 1).

WP1 §4.1, technical notes §2.1 and §7.4, WP3 §9.1: limit rows per company, ``trials`` as a
list, staff rows with ``valid_until``, ``staff_org_id``, ``subscription.paid_until``,
``invoice`` and ``reason``, ``pending_changes``, and ``refused_actions`` and ``notices`` in
the usage report.

Run with::

    bench --site <site> run-tests --module frappe_ticktix.plugins.entitlements.tests.test_contract_fields
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from unittest import mock

import frappe
from frappe.tests import UnitTestCase

from frappe_ticktix.plugins.entitlements import api, audit, checks, contract
from frappe_ticktix.plugins.entitlements.tests import helpers

COMPANY = "Acme Guards Ltd"


def _payload(**changes):
    payload = copy.deepcopy(helpers.hr_free().payload)
    payload.pop("provisioned", None)
    payload.update(changes)
    return payload


def _rejected(test, **changes):
    with test.assertRaises(contract.PayloadError):
        contract.validate_plan_payload(_payload(**changes))


# --------------------------------------------------------------------------------------
# Plan payload: validation
# --------------------------------------------------------------------------------------


class TestSchemaVersion(UnitTestCase):
    def test_schema_version_is_still_1(self):
        self.assertEqual(contract.SCHEMA_VERSION, 1)

    def test_another_schema_version_is_refused(self):
        _rejected(self, schema_version=2)

    def test_an_unknown_extra_field_is_ignored(self):
        """WP1 §4.1: forward compatible."""
        contract.validate_plan_payload(_payload(something_new={"a": 1}))


class TestLimitRowsPerCompany(UnitTestCase):
    def test_a_limit_can_be_one_object(self):
        contract.validate_plan_payload(
            _payload(limits={"hr.employees_cap": {"value": 500, "behaviour": "hard"}})
        )

    def test_a_limit_can_be_a_list_of_rows(self):
        """D34: a site-wide row and per-company rows for the same key."""
        contract.validate_plan_payload(
            _payload(
                limits={
                    "hr.employees_cap": [
                        {"value": 500, "behaviour": "hard", "company": COMPANY},
                        {"value": 2000, "behaviour": "hard"},
                    ]
                }
            )
        )

    def test_two_rows_for_the_same_company_are_refused(self):
        _rejected(
            self,
            limits={
                "hr.employees_cap": [
                    {"value": 500, "behaviour": "hard", "company": COMPANY},
                    {"value": 600, "behaviour": "hard", "company": COMPANY},
                ]
            },
        )

    def test_two_site_wide_rows_are_refused(self):
        _rejected(
            self,
            limits={"x": [{"value": 1, "behaviour": "hard"}, {"value": 2, "behaviour": "hard"}]},
        )

    def test_an_empty_list_is_refused(self):
        _rejected(self, limits={"x": []})

    def test_warn_at_pct_must_be_a_percentage(self):
        _rejected(self, limits={"x": {"value": 1, "behaviour": "hard", "warn_at_pct": 0.8}})


class TestTrialsList(UnitTestCase):
    def test_trials_is_a_list_with_one_entry_per_product(self):
        plan = contract.validate_plan_payload(
            _payload(
                trials=[
                    {"product": "hr", "plan": "Workforce", "ends_on": "2026-12-31",
                     "previous_plan": "Professional", "status": "active"},
                    {"product": "helpdesk", "plan": "Pro", "ends_on": "2026-11-30",
                     "previous_plan": "Starter", "status": "ended"},
                ]
            )
        )
        self.assertEqual([t["product"] for t in plan["trials"]], ["hr", "helpdesk"])

    def test_a_trial_with_an_unknown_status_is_refused(self):
        _rejected(self, trials=[{"product": "hr", "status": "paused"}])

    def test_a_trial_without_a_product_is_refused(self):
        _rejected(self, trials=[{"status": "active"}])

    def test_the_old_single_trial_is_read_as_a_list(self):
        """An older ticktix_control sent ``trial``; a site deployed first still reads it."""
        payload = _payload()
        payload.pop("trials")
        payload["trial"] = {"product": "hr", "plan": "Workforce", "status": "active"}
        plan = contract.validate_plan_payload(payload)
        self.assertEqual(plan["trials"][0]["product"], "hr")


class TestStaffRows(UnitTestCase):
    def test_staff_rows_carry_valid_until(self):
        contract.validate_plan_payload(
            _payload(
                staff_org_id="312345678901234567",
                staff=[{"zitadel_id": "2861948372", "email": "ravi@ticktix.com",
                        "level": "support", "via": "India Support",
                        "valid_until": "2026-12-12T18:00:00+05:30"}],
            )
        )

    def test_a_row_without_a_zitadel_id_is_refused(self):
        """D27: staff are recognised by Zitadel ID only."""
        _rejected(self, staff=[{"email": "ravi@ticktix.com"}])

    def test_staff_org_id_must_be_text(self):
        _rejected(self, staff_org_id=312345678901234567)

    def test_old_string_entries_become_rows_and_emails_are_dropped(self):
        plan = contract.validate_plan_payload(
            _payload(staff=["zitadel:2861948372", "ops@example.com"])
        )
        self.assertEqual(plan["staff"], [{"zitadel_id": "2861948372", "valid_until": None}])


class TestSubscriptionAdditions(UnitTestCase):
    INVOICE = {"number": "ACC-SINV-2026-00042", "amount": 41300.0, "currency": "INR",
               "due_date": "2026-12-07", "pay_url": None}

    def test_paid_until_invoice_and_reason_are_accepted(self):
        plan = contract.validate_plan_payload(
            _payload(
                subscription={"state": "suspended", "billing": "monthly", "reason": "unpaid",
                              "paid_until": "2026-11-30", "invoice": self.INVOICE}
            )
        )
        self.assertEqual(plan["subscription"]["invoice"]["number"], "ACC-SINV-2026-00042")
        self.assertIsNone(plan["subscription"]["grace_end"], "missing fields get defaults")

    def test_an_unknown_reason_is_refused(self):
        _rejected(self, subscription={"state": "suspended", "reason": "forgot"})

    def test_the_invoice_amount_must_be_a_number(self):
        """WP4 §4.7: the site formats it, so a pre-formatted string is wrong."""
        _rejected(self, subscription={"state": "grace",
                                      "invoice": {**self.INVOICE, "amount": "₹41,300.00"}})

    def test_the_invoice_needs_a_currency(self):
        _rejected(self, subscription={"state": "grace",
                                      "invoice": {**self.INVOICE, "currency": None}})


class TestPendingChanges(UnitTestCase):
    def test_a_booked_change_is_accepted(self):
        plan = contract.validate_plan_payload(
            _payload(pending_changes=[{"product": "hr", "plan": "free", "on": "2027-01-01"}])
        )
        self.assertEqual(plan["pending_changes"][0]["on"], "2027-01-01")

    def test_a_change_without_a_date_is_refused(self):
        _rejected(self, pending_changes=[{"product": "hr", "plan": "free"}])

    def test_an_empty_plan_has_every_new_field(self):
        empty = contract.empty_plan()
        for field in ("trials", "pending_changes", "staff_org_id", "staff"):
            self.assertIn(field, empty)
        for field in ("paid_until", "invoice", "reason"):
            self.assertIn(field, empty["subscription"])


# --------------------------------------------------------------------------------------
# Plan payload: how the site reads it
# --------------------------------------------------------------------------------------


class TestReadingLimitRows(UnitTestCase):
    LIMITS = {
        "platform.api_calls_per_hour": [
            {"value": 500, "behaviour": "hard", "company": COMPANY, "warn_at_pct": 90},
            {"value": 5000, "behaviour": "hard"},
        ]
    }

    def test_a_companys_own_row_applies_to_it(self):
        with helpers.use_plan(helpers.hr_free(limits=self.LIMITS)) as plan:
            limit = checks.get_limit("platform.api_calls_per_hour", company=COMPANY, plan=plan)
        self.assertEqual(limit["value"], 500)
        self.assertEqual(limit["warn_at"], 0.9, "warn_at_pct 90 is a 0.9 fraction")

    def test_another_company_gets_the_site_wide_row(self):
        with helpers.use_plan(helpers.hr_free(limits=self.LIMITS)) as plan:
            limit = checks.get_limit("platform.api_calls_per_hour", company="Other Ltd", plan=plan)
        self.assertEqual(limit["value"], 5000)

    def test_no_company_gets_the_site_wide_row(self):
        with helpers.use_plan(helpers.hr_free(limits=self.LIMITS)) as plan:
            self.assertEqual(checks.get_limit("platform.api_calls_per_hour", plan=plan)["value"], 5000)

    def test_a_company_only_limit_does_not_apply_site_wide(self):
        limits = {"platform.api_calls_per_hour": {"value": 500, "behaviour": "hard",
                                                  "company": COMPANY}}
        with helpers.use_plan(helpers.hr_free(limits=limits)) as plan:
            self.assertIsNone(checks.get_limit("platform.api_calls_per_hour", plan=plan))

    def test_a_cached_plan_with_the_old_warn_at_fraction_still_reads(self):
        limits = {"platform.api_calls_per_hour": {"value": 50, "behaviour": "hard",
                                                  "warn_at": 0.7}}
        with helpers.use_plan(helpers.hr_free(limits=limits)) as plan:
            self.assertEqual(checks.get_limit("platform.api_calls_per_hour", plan=plan)["warn_at"], 0.7)


class TestReadingStaffRows(UnitTestCase):
    def test_a_row_past_its_valid_until_is_not_staff(self):
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        plan = helpers.hr_free(
            staff=[
                {"zitadel_id": "expired", "valid_until": past},
                {"zitadel_id": "current", "valid_until": future},
                {"zitadel_id": "standing", "valid_until": None},
            ]
        )
        self.assertEqual(plan.staff_ids, frozenset({"current", "standing"}))

    def test_staff_org_id_is_read(self):
        self.assertEqual(helpers.hr_free(staff_org_id="312").staff_org_id, "312")


class TestReadingTrialsAndPendingChanges(UnitTestCase):
    TRIALS = [
        {"product": "hr", "plan": "Workforce", "ends_on": "2026-12-31",
         "previous_plan": "Professional", "status": "active", "notice_due": True},
        {"product": "helpdesk", "plan": "Pro", "ends_on": "2026-12-20",
         "previous_plan": "Starter", "status": "active", "notice_due": True},
    ]

    def test_trial_finds_each_products_trial(self):
        with helpers.use_plan(helpers.hr_workforce(trials=self.TRIALS)):
            self.assertEqual(checks.trial(product="helpdesk")["plan"], "Pro")
            self.assertEqual(len(checks.trials(status="active")), 2)

    def test_two_trials_ending_show_two_b6_banners(self):
        with helpers.use_plan(helpers.hr_workforce(trials=self.TRIALS)):
            codes = [b["code"] for b in api.banners()]
        self.assertEqual(codes.count("B6"), 2)

    def test_pending_changes_reach_the_plan_page(self):
        change = [{"product": "hr", "plan": "free", "on": "2027-01-01"}]
        with helpers.use_plan(helpers.hr_professional(pending_changes=change)) as plan:
            self.assertEqual(plan.pending_changes, change)


class TestInvoiceBanners(UnitTestCase):
    def test_the_amount_is_formatted_with_its_currency(self):
        subscription = {
            "due_date": "2026-12-07",
            "grace_end": "2026-12-22",
            "invoice": {"number": "ACC-SINV-2026-00042", "amount": 41300.0,
                        "currency": "INR", "due_date": "2026-12-07", "pay_url": None},
        }
        with helpers.use_plan(helpers.hr_professional(state="grace", subscription=subscription)):
            b4 = next(b for b in api.banners() if b["code"] == "B4")
        self.assertIn("ACC-SINV-2026-00042", b4["message"])
        self.assertIn(frappe.utils.fmt_money(41300.0, currency="INR"), b4["message"])


# --------------------------------------------------------------------------------------
# Usage report
# --------------------------------------------------------------------------------------


def _report(**changes):
    report = contract.usage_report(
        plan_ref="TTS-00042-R1",
        from_date="2026-12-01",
        to_date="2026-12-07",
        readings=[{"date": "2026-12-07", "key": "hr.employees", "company": "", "value": 61}],
    )
    report.update(changes)
    return report


class TestUsageReportAdditions(UnitTestCase):
    def test_the_report_carries_refused_actions_and_notices(self):
        report = contract.usage_report(
            plan_ref=None, from_date="2026-12-01", to_date="2026-12-07", readings=[],
            refused_actions=[{"day": "2026-12-06", "key": "hr.live_tracking", "count": 7,
                              "users": 2}],
            notices=[{"key": "asset.count", "company": "", "kind": "block", "value": 352,
                      "limit": 250, "blocks": 2, "at": "2026-06-14T10:20:00+05:30"}],
        )
        self.assertEqual(report["refused_actions"][0]["users"], 2)
        self.assertEqual(report["notices"][0]["kind"], "block")
        contract.validate_usage_report(report)

    def test_both_default_to_empty_lists(self):
        report = _report()
        self.assertEqual(report["refused_actions"], [])
        self.assertEqual(report["notices"], [])

    def test_a_refused_action_without_a_day_is_refused(self):
        with self.assertRaises(contract.PayloadError):
            contract.validate_usage_report(
                _report(refused_actions=[{"key": "x", "count": 1, "users": 1}])
            )

    def test_users_must_be_a_count_not_names(self):
        with self.assertRaises(contract.PayloadError):
            contract.validate_usage_report(
                _report(refused_actions=[{"day": "2026-12-06", "key": "x", "count": 1,
                                          "users": ["a@example.com"]}])
            )

    def test_a_notice_without_a_kind_is_refused(self):
        with self.assertRaises(contract.PayloadError):
            contract.validate_usage_report(_report(notices=[{"key": "x", "value": 1}]))


class TestRefusedActionsRollup(UnitTestCase):
    def test_refusals_are_grouped_by_day_and_key_with_a_count_of_people(self):
        refusals = [
            {"day": "2026-12-06", "kind": "feature_not_in_plan", "key": "hr.live_tracking",
             "doctype": "Location Tracking", "count": 5},
            {"day": "2026-12-06", "kind": "feature_not_in_plan", "key": "hr.live_tracking",
             "doctype": None, "count": 2},
            {"day": "2026-12-07", "kind": "limit_reached", "key": "hr.employees",
             "doctype": "Employee", "count": 1},
        ]
        users = {"2026-12-06|hr.live_tracking": ["a@example.com", "b@example.com"],
                 "2026-12-07|hr.employees": ["a@example.com"]}

        self.assertEqual(
            audit.refused_actions(refusals, users),
            [
                {"day": "2026-12-06", "key": "hr.live_tracking", "count": 7, "users": 2},
                {"day": "2026-12-07", "key": "hr.employees", "count": 1, "users": 1},
            ],
        )

    def test_a_drained_report_names_nobody(self):
        """§11: counts only. ``users`` is a number."""
        store: dict = {}
        fake_cache = mock.Mock()
        fake_cache.get_value.side_effect = lambda key: copy.deepcopy(store.get(key))
        fake_cache.set_value.side_effect = lambda key, value: store.__setitem__(key, copy.deepcopy(value))
        fake_cache.delete_value.side_effect = lambda key: store.pop(key, None)

        with mock.patch.object(frappe, "cache", return_value=fake_cache), \
             mock.patch.object(audit, "_spool_path", return_value="/nonexistent/ticktix-spool.json"):
            audit.record_refusal(audit.REFUSAL_FEATURE, "hr.live_tracking", doctype="X")
            audit.record_refusal(audit.REFUSAL_FEATURE, "hr.live_tracking", doctype="X")
            drained = audit.drain()

        [row] = drained["refused_actions"]
        self.assertEqual(row["count"], 2)
        self.assertEqual(row["users"], 1)
        self.assertNotIn(frappe.session.user, str(drained["refused_actions"]))
