"""
The security fixes from the code review of 6 Dec 2026 (Session 1, Task 2), one test class per
finding.

``code-review-feature-plan-restrictions.md`` §2 (CS-1 to CS-6) and §5 (C-1 to C-5), with
WP1 §7.1, WP2 §4.5 and README rule 10. Decisions D21, D27, D62, D63.

Run with::

    bench --site <site> run-tests --module frappe_ticktix.plugins.entitlements.tests.test_security_fixes
"""

from __future__ import annotations

import contextlib
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests import UnitTestCase

from frappe_ticktix.plugins.entitlements import cache, checks, contract, messages, plan as plan_module
from frappe_ticktix.plugins.entitlements.guards import request as request_guard
from frappe_ticktix.plugins.entitlements.meters import counters
from frappe_ticktix.plugins.entitlements.tests import helpers

CLIENT = "client.admin@example.com"
SUBJECT = "312345678901234567"


@contextlib.contextmanager
def signed_in_as(user: str, *, staff_subject: str | None = None, in_request: bool = False):
    """Run the block as ``user``, optionally with a verified staff subject in the session and
    an HTTP request present, then put everything back."""
    previous_user = frappe.session.user
    had_request = hasattr(frappe.local, "request")
    previous_request = getattr(frappe.local, "request", None)

    frappe.set_user(user)
    if staff_subject:
        frappe.local.session.data[checks.STAFF_SESSION_KEY] = staff_subject
    if in_request:
        frappe.local.request = SimpleNamespace(path="/app", headers={})
    elif had_request:
        del frappe.local.request
    cache.clear()

    try:
        yield
    finally:
        frappe.set_user(previous_user)
        if had_request:
            frappe.local.request = previous_request
        elif hasattr(frappe.local, "request"):
            del frappe.local.request
        cache.clear()


def _plan_with_staff(staff: list[str], *, age: timedelta = timedelta(0)):
    plan = helpers.hr_free(staff=staff)
    plan.fetched_at = datetime.now(timezone.utc) - age
    return plan


# --------------------------------------------------------------------------------------
# CS-1: staff are recognised from the verified session only
# --------------------------------------------------------------------------------------


class TestCS1StaffFromTheSessionOnly(UnitTestCase):
    def test_the_verified_session_subject_makes_staff(self):
        with helpers.use_plan(_plan_with_staff([f"zitadel:{SUBJECT}"])):
            with signed_in_as(CLIENT, staff_subject=SUBJECT):
                self.assertTrue(checks.is_staff())

    def test_a_subject_copied_onto_the_users_own_record_is_not_trusted(self):
        """The CS-1 attack: a client admin copies a real staff member's Zitadel ID onto their
        own User Social Login row. Nothing read back from the client's database counts."""
        with helpers.use_plan(_plan_with_staff([f"zitadel:{SUBJECT}"])):
            with signed_in_as(CLIENT):
                with mock.patch.object(frappe.db, "get_value", return_value=SUBJECT):
                    self.assertFalse(checks.is_staff())

    def test_is_staff_never_answers_yes_for_another_user(self):
        """Meters and user lists use staff_user_ids(); is_staff answers for the session only."""
        with helpers.use_plan(_plan_with_staff([f"zitadel:{SUBJECT}"])):
            with signed_in_as(CLIENT, staff_subject=SUBJECT):
                self.assertFalse(checks.is_staff("someone.else@example.com"))

    def test_a_staff_list_older_than_four_hours_is_not_trusted(self):
        """D27: the staff list is trusted for 4 hours without a fresh plan."""
        stale = _plan_with_staff([f"zitadel:{SUBJECT}"], age=timedelta(hours=4, minutes=1))
        with helpers.use_plan(stale):
            with signed_in_as(CLIENT, staff_subject=SUBJECT):
                self.assertFalse(checks.is_staff())

    def test_a_subject_not_on_the_list_is_not_staff(self):
        with helpers.use_plan(_plan_with_staff(["zitadel:somebody-else"])):
            with signed_in_as(CLIENT, staff_subject=SUBJECT):
                self.assertFalse(checks.is_staff())

    def test_a_copied_subject_hides_nobody_from_the_meters(self):
        """staff_user_ids() counts a subject only when exactly one user holds it."""
        rows = [
            frappe._dict(parent="real.staff@ticktix.com", userid=SUBJECT),
            frappe._dict(parent=CLIENT, userid=SUBJECT),
            frappe._dict(parent="other.staff@ticktix.com", userid="777"),
        ]
        with helpers.use_plan(_plan_with_staff([f"zitadel:{SUBJECT}", "zitadel:777"])):
            with mock.patch.object(frappe, "get_all", return_value=rows):
                self.assertEqual(checks.staff_user_ids(), {"other.staff@ticktix.com"})


# --------------------------------------------------------------------------------------
# CS-4: never by email
# --------------------------------------------------------------------------------------


class TestCS4NeverByEmail(UnitTestCase):
    def test_an_email_entry_never_makes_staff(self):
        with helpers.use_plan(_plan_with_staff([CLIENT])):
            with signed_in_as(CLIENT, staff_subject=SUBJECT):
                self.assertFalse(checks.is_staff())

    def test_an_email_entry_does_not_leave_a_user_off_the_meters(self):
        with helpers.use_plan(_plan_with_staff([CLIENT])):
            with mock.patch.object(frappe, "get_all", return_value=[]) as get_all:
                self.assertEqual(checks.staff_user_ids(), set())
                get_all.assert_not_called()


# --------------------------------------------------------------------------------------
# CS-6 and PO-4: Administrator stays with Ticktix but is gated by the plan like a client
# --------------------------------------------------------------------------------------


class TestCS6Administrator(UnitTestCase):
    def test_administrator_signed_in_is_gated_too(self):
        """PO-4: only a Ticktix staff sign-in passes the plan, not Administrator."""
        with helpers.use_plan(helpers.hr_free()):
            with signed_in_as("Administrator", in_request=True):
                self.assertFalse(checks.is_staff())
                self.assertFalse(checks.has_feature("payroll.core"))

    def test_a_scheduled_job_running_as_administrator_is_still_gated(self):
        """BR-16: scheduled jobs respect the plan. A job has no request, so no bypass."""
        with helpers.use_plan(helpers.hr_free()):
            with signed_in_as("Administrator", in_request=False):
                self.assertFalse(checks.is_staff())
                self.assertFalse(checks.has_feature("payroll.core"))

    def test_a_client_admin_with_every_role_is_not_a_bypass(self):
        """D21: the client's Company Admin has every role except Administrator."""
        with helpers.use_plan(helpers.hr_free()):
            with signed_in_as(CLIENT, in_request=True):
                with mock.patch.object(frappe, "get_roles", return_value=["System Manager"]):
                    self.assertFalse(checks.is_staff())
                    self.assertFalse(checks.has_feature("payroll.core"))


# --------------------------------------------------------------------------------------
# CS-2: the switch that turns enforcement off comes from common_site_config.json only
# --------------------------------------------------------------------------------------


class TestCS2EnforcementSwitch(UnitTestCase):
    def test_the_key_in_site_config_does_not_switch_enforcement_off(self):
        with helpers.use_plan(helpers.hr_free()):
            with (
                mock.patch.object(frappe.local, "conf", frappe._dict({checks.BENCH_DISABLE_KEY: 1})),
                mock.patch.object(frappe, "get_common_site_config", return_value=frappe._dict()),
            ):
                cache.clear()
                self.assertFalse(checks.enforcement_suspended())

    def test_the_key_in_common_site_config_does(self):
        with helpers.use_plan(helpers.hr_free()):
            with mock.patch.object(
                frappe,
                "get_common_site_config",
                return_value=frappe._dict({checks.BENCH_DISABLE_KEY: 1}),
            ):
                cache.clear()
                self.assertTrue(checks.enforcement_suspended())
        cache.clear()


# --------------------------------------------------------------------------------------
# CS-3: the plan reply is verified
# --------------------------------------------------------------------------------------

SITE_ID = "TTS-00042"
SECRET = "a" * 64


def _reply(message, *, site_id=SITE_ID, secret=SECRET, signed=True, sent_at=None):
    headers, body = contract.signed_reply(site_id, secret, message)
    if sent_at is not None:
        timestamp = sent_at.isoformat()
        headers[contract.HEADER_TIMESTAMP] = timestamp
        headers[contract.HEADER_SIGNATURE] = contract.sign(secret, timestamp, body)
    if not signed:
        headers = {"Content-Type": "application/json"}
    return headers, body


class TestCS3SignedReply(UnitTestCase):
    def test_a_signed_reply_is_accepted(self):
        headers, body = _reply({"features": ["hr.core"]})
        self.assertEqual(
            contract.verify_reply(SITE_ID, SECRET, headers, body), {"features": ["hr.core"]}
        )

    def test_an_unsigned_reply_is_refused(self):
        headers, body = _reply({"features": ["everything"]}, signed=False)
        with self.assertRaises(contract.SignatureError):
            contract.verify_reply(SITE_ID, SECRET, headers, body)

    def test_a_reply_signed_with_another_secret_is_refused(self):
        headers, body = _reply({"features": ["everything"]}, secret="b" * 64)
        with self.assertRaises(contract.SignatureError):
            contract.verify_reply(SITE_ID, SECRET, headers, body)

    def test_a_reply_for_another_site_is_refused(self):
        headers, body = _reply({"features": ["everything"]}, site_id="TTS-00001")
        with self.assertRaises(contract.SignatureError):
            contract.verify_reply(SITE_ID, SECRET, headers, body)

    def test_an_old_reply_is_refused(self):
        headers, body = _reply(
            {"features": ["everything"]},
            sent_at=datetime.now(timezone.utc) - timedelta(minutes=11),
        )
        with self.assertRaises(contract.SignatureError):
            contract.verify_reply(SITE_ID, SECRET, headers, body)

    def test_the_previous_secret_is_accepted_during_a_rotation(self):
        headers, body = _reply({"features": ["hr.core"]}, secret="p" * 64)
        self.assertEqual(
            contract.verify_reply(SITE_ID, SECRET, headers, body, accept_also="p" * 64),
            {"features": ["hr.core"]},
        )

    def test_verify_says_which_secret_matched(self):
        """Our ERP signs its reply with the secret that verified the request (WP4 §5.1)."""
        body = b"{}"
        timestamp = datetime.now(timezone.utc).isoformat()
        signature = contract.sign("p" * 64, timestamp, body)
        self.assertEqual(
            contract.verify(SECRET, timestamp, signature, body, accept_also="p" * 64), "p" * 64
        )

    def test_fetch_keeps_the_cached_plan_when_the_reply_is_unsigned(self):
        """A wrong URL or a man-in-the-middle cannot serve a richer plan (CS-3)."""
        served = helpers.build_plan(features=["hr.core", "payroll.core"]).payload
        headers, body = _reply(served, signed=False)
        result = self._fetch(headers, body)
        self.assertNotIn("payroll.core", result.features)
        self.write_file_cache.assert_not_called()

    def test_fetch_takes_a_correctly_signed_plan(self):
        served = helpers.build_plan(features=["hr.core", "payroll.core"]).payload
        headers, body = _reply(served)
        result = self._fetch(headers, body)
        self.assertIn("payroll.core", result.features)
        self.write_file_cache.assert_called_once()

    def _fetch(self, headers, body):
        response = SimpleNamespace(
            headers=headers, content=body, raise_for_status=lambda: None
        )
        config = {"url": "https://erp.example.com", "site_id": SITE_ID, "secret": SECRET,
                  "previous_secret": None}
        with (
            helpers.use_plan(helpers.hr_free()),
            mock.patch.object(plan_module, "get_control_config", return_value=config),
            mock.patch("requests.post", return_value=response),
            mock.patch.object(plan_module, "_write_file_cache") as self.write_file_cache,
            mock.patch.object(plan_module, "_write_redis_cache"),
            mock.patch.object(plan_module, "_on_change"),
            mock.patch.object(plan_module, "_report_fetch_failure"),
        ):
            return plan_module.fetch()


# --------------------------------------------------------------------------------------
# CS-5: the request guard runs after every kind of sign-in
# --------------------------------------------------------------------------------------


class TestCS5GuardAfterSignIn(UnitTestCase):
    GUARD = "frappe_ticktix.plugins.entitlements.guards.request.guard"

    def test_the_guard_is_an_auth_hook(self):
        """auth_hooks run in validate_auth, after API key, OAuth, cookie and JWT sign-in."""
        self.assertIn(self.GUARD, frappe.get_hooks("auth_hooks"))

    def test_the_guard_is_not_in_before_request(self):
        """In before_request an API-key or OAuth caller is still Guest."""
        self.assertNotIn(self.GUARD, frappe.get_hooks("before_request"))


# --------------------------------------------------------------------------------------
# C-1 to C-5
# --------------------------------------------------------------------------------------


class TestC1ContinuousIntegration(UnitTestCase):
    def test_ci_runs_frappe_v16_with_every_app_the_gates_cover(self):
        path = os.path.join(frappe.get_app_path("frappe_ticktix"), "..", ".github", "workflows", "ci.yml")
        if not os.path.exists(path):
            self.skipTest("the repository's .github folder is not on this bench")
        with open(path, encoding="utf-8") as f:
            ci = f.read()
        self.assertIn("python-version: '3.14'", ci)
        self.assertIn("node-version: 24", ci)
        self.assertIn("install-app erpnext hrms telephony helpdesk crm frappe_ticktix", ci)


class TestC2CustomFieldHook(UnitTestCase):
    def test_no_doc_event_uses_after_save(self):
        """Frappe has no after_save event; a hook on it never fires (WP0 §3)."""
        from frappe_ticktix import hooks

        for doctype, events in hooks.doc_events.items():
            with self.subTest(doctype=doctype):
                self.assertNotIn("after_save", events)

    def test_custom_field_sync_runs_on_update(self):
        from frappe_ticktix import hooks

        self.assertIn("on_update", hooks.doc_events["Custom Field"])


class TestC3FlatBootstrapKeys(UnitTestCase):
    def _config(self, conf):
        from frappe_ticktix.config.config_manager import get_control_config

        with mock.patch.object(frappe.local, "conf", frappe._dict(conf)):
            return get_control_config()

    def test_the_three_flat_keys_are_read(self):
        config = self._config(
            {
                "ticktix_control_url": "https://erp.example.com/",
                "ticktix_site_id": SITE_ID,
                "ticktix_site_secret": SECRET,
                "ticktix_site_secret_previous": "p" * 64,
            }
        )
        self.assertEqual(config["url"], "https://erp.example.com")
        self.assertEqual(config["site_id"], SITE_ID)
        self.assertEqual(config["secret"], SECRET)
        self.assertEqual(config["previous_secret"], "p" * 64)

    def test_the_old_nested_group_is_not_read(self):
        """A nested ticktix.control group can only be made internal in Press as a whole."""
        config = self._config(
            {"ticktix": {"control": {"url": "https://x", "site_id": SITE_ID, "secret": SECRET}}}
        )
        self.assertFalse(config["site_id"])
        self.assertFalse(config["secret"])


class TestC4ErpUsersLeaveOutCrmSeats(UnitTestCase):
    def test_sales_user_given_with_a_crm_seat_is_not_an_erp_user(self):
        roles = [
            # Sales User only because of the CRM seat: not counted
            frappe._dict(parent="crm.agent@example.com", role="Sales User"),
            frappe._dict(parent="crm.agent@example.com", role="CRM Agent"),
            # a CRM viewer who also works in accounts: counted
            frappe._dict(parent="accounts@example.com", role="Sales User"),
            frappe._dict(parent="accounts@example.com", role="Accounts User"),
            frappe._dict(parent="accounts@example.com", role="CRM Viewer"),
            # a sales clerk with no CRM seat: counted
            frappe._dict(parent="clerk@example.com", role="Sales User"),
        ]
        users = {"crm.agent@example.com", "accounts@example.com", "clerk@example.com"}
        with (
            mock.patch.object(counters, "_users_with_roles", return_value=users),
            mock.patch.object(frappe, "get_all", return_value=roles),
        ):
            self.assertEqual(counters.erp_users(), 2)


class TestC5NoMessageM8(UnitTestCase):
    """D63: ERPNext's old CRM and ticket screens are hidden; a direct link gets "not found"."""

    def test_m8_is_gone(self):
        self.assertNotIn("M8", messages.ON_SCREEN)
        self.assertFalse(hasattr(messages, "M8_ALTERNATIVE"))

    def test_a_closed_screen_answers_not_found(self):
        with helpers.use_plan(helpers.facility_company()):
            with signed_in_as(CLIENT, in_request=True):
                with self.assertRaises(frappe.DoesNotExistError):
                    checks.refuse_feature("erp.legacy_crm", doctype="Lead")

    def test_not_found_wins_when_a_closed_key_is_not_the_first(self):
        with self.assertRaises(frappe.DoesNotExistError):
            checks.refuse_feature(("payroll.core", "erp.legacy_support"), doctype="Issue")

    def test_m1_not_m8_if_a_closed_key_ever_reaches_the_message(self):
        with helpers.use_plan(helpers.facility_company()):
            text = messages.feature_refused("erp.legacy_crm", is_admin=True)
        self.assertNotIn("not available on any plan", text)

    def test_a_direct_link_to_a_closed_screen_is_not_found_not_an_upgrade(self):
        with helpers.use_plan(helpers.facility_company()):
            with signed_in_as(CLIENT, in_request=True):
                with mock.patch.object(request_guard.audit, "record_refusal"):
                    with self.assertRaises(frappe.DoesNotExistError):
                        request_guard._check_doctype("Lead")

    def test_a_feature_on_a_higher_plan_still_gets_a_plan_message(self):
        with helpers.use_plan(helpers.hr_free()):
            with signed_in_as(CLIENT, in_request=True):
                with self.assertRaises(checks.FeatureNotInPlan):
                    checks.refuse_feature("payroll.core")
