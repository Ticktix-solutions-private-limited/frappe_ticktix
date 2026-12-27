"""
The worked scenarios of BRD §10, as tests.

They are written in the requirements "to be used as acceptance tests", so that is what they
are here. Each test names its scenario, and the assertions are the sentences of the
scenario, in order.

Run with::

    bench --site <site> run-tests --module frappe_ticktix.plugins.entitlements.tests.test_scenarios
"""

from __future__ import annotations

from unittest import mock

import frappe

# UnitTestCase, not the deprecated FrappeTestCase. The latter is handled by Frappe's
# "old-frappe-test-class-category" compatibility path, which generates every test record the
# app's doctypes depend on before anything runs. On a populated site that means ERPNext
# trying to create a fiscal year that is already there, and the whole suite fails before it
# starts. These tests build their documents in memory and never need a fixture.
from frappe.tests import UnitTestCase

from frappe_ticktix.plugins.entitlements import checks, registry
from frappe_ticktix.plugins.limits import freeze
from frappe_ticktix.plugins.entitlements.guards import docs, request as request_guard, settings
from frappe_ticktix.plugins.entitlements.tests import helpers


class TestFeatureResolution(UnitTestCase):
    """What has_feature answers, which everything else rests on."""

    def test_free_plan_has_no_payroll_by_any_route(self):
        """Scenario 1: the client's payroll screens have never been visible."""
        with helpers.use_plan(helpers.hr_free()):
            self.assertTrue(checks.has_feature("hr.core"))
            self.assertFalse(checks.has_feature("payroll.core"))
            self.assertFalse(checks.has_feature("payroll.statutory"))
            self.assertTrue(checks.has_product("hr"))
            self.assertFalse(checks.has_product("crm"))

    def test_sso_mobile_and_export_are_never_restricted(self):
        """BRL-9: on every plan and in every state, including a lapsed account."""
        for plan in (
            helpers.hr_free(),
            helpers.hr_free(state="read_only"),
            helpers.hr_free(state="suspended"),
            helpers.hr_free(state="closed"),
        ):
            with helpers.use_plan(plan):
                state = plan.state
                self.assertTrue(checks.has_feature("platform.sso"), state)
                self.assertTrue(checks.has_feature("platform.mobile_app"), state)
                self.assertTrue(checks.has_feature("platform.data_export"), state)
                self.assertTrue(checks.has_feature("platform.storage"), state)

    def test_suspended_account_loses_everything_else(self):
        """BR-8: a paused account has only the always-on features."""
        with helpers.use_plan(helpers.hr_professional(state="suspended")):
            self.assertFalse(checks.has_feature("payroll.core"))
            self.assertFalse(checks.has_feature("hr.core"))
            self.assertTrue(checks.has_feature("platform.sso"))

    def test_unplaced_feature_is_off(self):
        """BRL-14: a key not in the plan is off, which covers anything new upstream."""
        with helpers.use_plan(helpers.hr_professional()):
            self.assertFalse(checks.has_feature("hr.training"))
            self.assertFalse(checks.has_feature("hr.vehicle"))
            self.assertFalse(checks.has_feature("ops.canteen"))
            self.assertFalse(checks.has_feature("crm.lending_fields"))
            self.assertFalse(checks.has_feature("platform.ai_assistant"))
            self.assertFalse(checks.has_feature("this.key.does.not.exist"))

    def test_server_code_needs_dedicated_hosting(self):
        """D15: whatever the contract says, because the switch is bench-wide."""
        granted = [{"key": "custom.server_code", "value": True, "reason": "contract"}]

        with helpers.use_plan(
            helpers.hr_professional(overrides=granted, hosting="shared")
        ):
            self.assertFalse(checks.has_feature("custom.server_code"))

        with helpers.use_plan(
            helpers.hr_professional(overrides=granted, hosting="dedicated")
        ):
            self.assertTrue(checks.has_feature("custom.server_code"))

    def test_dependent_feature_needs_its_parent(self):
        """payroll.statutory without payroll.core resolves to off."""
        plan = helpers.hr_professional()
        plan.payload["features"] = ["hr.core", "payroll.statutory"]
        with helpers.use_plan(plan):
            self.assertFalse(checks.has_feature("payroll.core"))
            self.assertFalse(checks.has_feature("payroll.statutory"))

    def test_override_switches_a_feature_both_ways(self):
        """BR-2.4: any single feature can be overridden for one client."""
        on = helpers.hr_professional(
            overrides=[{"key": "hr.live_tracking", "value": True, "reason": "demo"}]
        )
        with helpers.use_plan(on):
            self.assertTrue(checks.has_feature("hr.live_tracking"))

        off = helpers.hr_professional(
            overrides=[{"key": "payroll.core", "value": False, "reason": "dispute"}]
        )
        with helpers.use_plan(off):
            self.assertFalse(checks.has_feature("payroll.core"))

    def test_expired_override_reverts_on_its_own(self):
        """BR-12.1: a support override has an end date and reverts automatically."""
        expired = helpers.hr_professional(
            overrides=[
                {
                    "key": "hr.live_tracking",
                    "value": True,
                    "reason": "support",
                    "until": "2020-01-01",
                }
            ]
        )
        with helpers.use_plan(expired):
            self.assertFalse(checks.has_feature("hr.live_tracking"))

    def test_unprovisioned_site_has_nothing_on(self):
        """TN §2.1: a site that has never been given a plan shows B8 and gates everything."""
        blank = helpers.hr_professional()
        blank.provisioned = False
        blank.payload["provisioned"] = False
        with helpers.use_plan(blank):
            self.assertFalse(checks.has_feature("hr.core"))
            self.assertFalse(checks.has_product("hr"))
            # Still not "everything off": the never-restricted features hold (BRL-9).
            self.assertTrue(checks.has_feature("platform.sso"))


class TestBackDoors(UnitTestCase):
    """Scenario 9 and F4: the overlaps that would give a product away free."""

    def test_erpnext_own_crm_is_closed_for_everyone(self):
        """D9: Frappe CRM is the only CRM, and the duplicate screens are closed for all.

        Asserted even for the facility company, which has bought CRM: D9 closes these
        screens for every client, whether or not they have the paid product.
        """
        with helpers.use_plan(helpers.facility_company()):
            self.assertFalse(checks.has_feature("erp.legacy_crm"))

            for doctype in ("Lead", "Opportunity", "Prospect", "Email Campaign", "Campaign"):
                keys = registry.keys_for_doctype(doctype, "CRM")
                self.assertIn("erp.legacy_crm", keys, doctype)
                self.assertFalse(
                    any(checks.has_feature(key) for key in keys),
                    f"{doctype} should be closed for every client (D9)",
                )

    def test_erpnext_own_ticketing_is_closed_for_everyone(self):
        """D9: Helpdesk is the only ticket system, and ERPNext's own is closed for all."""
        with helpers.use_plan(helpers.facility_company()):
            self.assertFalse(checks.has_feature("erp.legacy_support"))

            for doctype in ("Issue", "Warranty Claim", "Service Level Agreement"):
                keys = registry.keys_for_doctype(doctype, "Support")
                self.assertIn("erp.legacy_support", keys, doctype)

    def test_a_product_whose_app_is_absent_resolves_to_off(self):
        """A key with nothing to gate is off, which is also the real fleet behaviour.

        Helpdesk and CRM are separate apps and a client may have neither. Their keys are
        registered and their gates are written, but on a site without the app there is
        nothing to switch on, so has_feature says no and nothing imports the missing app.
        """
        from frappe_ticktix.plugins.entitlements.checks import _app_installed

        with helpers.use_plan(helpers.facility_company()):
            for key, app in (("crm.core", "crm"), ("helpdesk.core", "helpdesk")):
                feature = registry.FEATURES_BY_KEY[key]
                self.assertEqual(feature.requires_app, app)
                self.assertEqual(
                    checks.has_feature(key),
                    _app_installed(app),
                    f"{key} should resolve to whether {app} is installed",
                )

    def test_erpnext_contract_stays_open_for_assets(self):
        """D9: Contract is deliberately NOT closed. It is the AMC basis under D8."""
        with helpers.use_plan(helpers.facility_company()):
            keys = registry.keys_for_doctype("Contract", "CRM")
            self.assertEqual(keys, ("asset.client_site",))
            self.assertTrue(checks.has_feature("asset.client_site"))

    def test_assets_only_client_cannot_reach_selling_or_accounts(self):
        """Scenario 9: an assets-only client cannot open Sales Invoice."""
        assets_only = helpers.build_plan(
            products={
                "asset": {
                    "plan": "band-101-500",
                    "meter": "asset.count",
                    "band_min": 101,
                    "band_max": 500,
                }
            },
            features=["asset.register", "asset.depreciation", "asset.maintenance"],
        )
        with helpers.use_plan(assets_only):
            self.assertTrue(checks.has_feature("asset.register"))
            for key in ("erp.selling", "erp.buying", "erp.stock", "erp.accounts"):
                self.assertFalse(checks.has_feature(key), key)

            keys = registry.keys_for_doctype("Sales Invoice", "Accounts")
            self.assertEqual(keys, ("erp.accounts",))
            self.assertFalse(any(checks.has_feature(k) for k in keys))

    def test_hr_mobile_app_hides_payroll_screens_below_professional(self):
        """F4 and BR-5.3: the HR app's salary slip and expense screens on a plan without them."""
        from frappe_ticktix.plugins.entitlements.guards.frontend import mobile_app_views

        with helpers.use_plan(helpers.hr_free()):
            views = mobile_app_views()
            for view in ("salary-slip", "expense-claim", "employee-advance"):
                self.assertIn(view, views["withheld"], view)

        with helpers.use_plan(helpers.hr_professional()):
            views = mobile_app_views()
            self.assertIn("salary-slip", views["allowed"])
            self.assertIn("expense-claim", views["allowed"])
            # Shift screens are Workforce, so still withheld on Professional.
            self.assertIn("shift-request", views["withheld"])

    def test_sales_user_role_is_not_a_crm_seat(self):
        """F4 and D4: a billing clerk raising sales orders is not billed as a CRM user."""
        from frappe_ticktix.plugins.entitlements.meters import counters

        self.assertEqual(counters.CRM_BILLED_ROLE, "CRM Agent")
        self.assertNotIn("Sales User", [counters.CRM_BILLED_ROLE])
        self.assertIn("Sales User", counters.ERP_DESK_ROLES)


class TestCapsAndLimits(UnitTestCase):
    """Scenario 1 and BR-4: free plans are capped firmly."""

    def test_hard_cap_refuses_and_a_metered_limit_does_not(self):
        with helpers.use_plan(helpers.hr_free()):
            self.assertEqual(checks.product_plan("hr").get("hard_cap"), 10)

        with helpers.use_plan(helpers.hr_professional()):
            self.assertIsNone(checks.product_plan("hr").get("hard_cap"))
            self.assertEqual(checks.product_plan("hr").get("included"), 20)

    def test_limit_behaviour_comes_from_the_plan(self):
        """BR-6: every limit's behaviour is configurable, never an if in a guard."""
        soft = helpers.hr_free(
            limits={"helpdesk.tickets_per_month": {"value": 300, "behaviour": "soft"}}
        )
        with helpers.use_plan(soft):
            verdict = checks.check_limit("helpdesk.tickets_per_month", increment=1000)
            self.assertTrue(verdict["allowed"], "a soft limit never blocks (D11)")
            self.assertEqual(verdict["behaviour"], "soft")

        hard = helpers.hr_free(
            limits={"platform.storage_gb": {"value": 1, "behaviour": "hard"}}
        )
        with helpers.use_plan(hard):
            verdict = checks.check_limit("platform.storage_gb", increment=99)
            self.assertFalse(verdict["allowed"], "a hard limit refuses (D11)")

    def test_unlimited_and_absent_limits_never_block(self):
        with helpers.use_plan(helpers.hr_professional()):
            self.assertIsNone(checks.get_limit("hr.geo_points_per_day"))
            self.assertTrue(checks.check_limit("hr.geo_points_per_day", increment=10**9)["allowed"])

        unlimited = helpers.hr_professional(
            limits={"custom.doctypes": {"value": 10, "behaviour": "unlimited"}}
        )
        with helpers.use_plan(unlimited):
            self.assertIsNone(checks.get_limit("custom.doctypes"))

    def test_a_limit_override_raises_the_ceiling(self):
        """BR-13.2: ops can raise a client's storage ceiling from our ERP."""
        raised = helpers.hr_professional(
            overrides=[{"key": "platform.storage_gb", "value": 100, "reason": "sold an upgrade"}]
        )
        with helpers.use_plan(raised):
            self.assertEqual(checks.get_limit("platform.storage_gb")["value"], 100)


class TestLifecycle(UnitTestCase):
    """Scenario 7 and D14: unpaid, handled firmly but fairly."""

    def test_grace_keeps_full_access(self):
        with helpers.use_plan(helpers.hr_professional(state="grace")):
            self.assertTrue(checks.is_in_grace())
            self.assertFalse(checks.is_read_only())
            self.assertTrue(checks.has_feature("payroll.core"), "grace is full access")

    def test_read_only_refuses_writes(self):
        with helpers.use_plan(helpers.hr_professional(state="read_only")):
            self.assertTrue(checks.is_read_only())
            # The feature is still in the plan: it is the writing that stops.
            self.assertTrue(checks.has_feature("payroll.core"))

    def test_read_only_still_lets_payroll_in_progress_finish(self):
        """D14 and O5: an unpaid invoice of ours must not stop a client's people being paid.

        Moved to WP6 (``lifecycle.payroll``), which reads the last read-only day."""
        from frappe_ticktix.plugins.lifecycle import payroll

        plan = helpers.hr_professional(state="read_only", subscription={"readonly_end": "2026-12-31"})
        with helpers.use_plan(plan):
            inside = frappe.get_doc({"doctype": "Salary Slip", "end_date": "2026-12-15"})
            self.assertTrue(payroll.allows(inside), "a pay period ending inside read-only may be finished")
            outside = frappe.get_doc({"doctype": "Salary Slip", "end_date": "2027-02-15"})
            self.assertFalse(payroll.allows(outside), "a pay period ending after it may not")

    def test_read_only_does_not_break_logging_an_error(self):
        """The fault this was found by, and the worst one the guard could have.

        ``frappe.log_error`` is what every error handler in Frappe calls, and it works by
        inserting an ``Error Log``. While the guard refused that insert, any error at all
        became a second, fatal error inside the handler — so a failed logo download took
        the whole Plan and Usage page down with a ``PermissionError`` about read-only.
        """
        with helpers.use_plan(helpers.hr_professional(state="read_only")):
            frappe.log_error("read-only must not break logging", "Entitlements test")

    def test_read_only_still_lets_a_client_sign_in(self):
        """Read-only means view and export everything, so signing in has to work.

        Frappe records every sign-in as an ``Activity Log``, inserted through the document
        API with ``ignore_permissions``. That skips the permission system but not the write
        guard, so gating it would have locked every client out of a read-only account —
        the opposite of what read-only is for (BR-8).
        """
        with helpers.use_plan(helpers.hr_professional(state="read_only")):
            sign_in = frappe.get_doc(
                {
                    "doctype": "Activity Log",
                    "user": "Administrator",
                    "operation": "Login",
                    "status": "Success",
                    "subject": "signed in during read-only",
                }
            )
            docs._guard(sign_in, creating=True)

    def test_read_only_still_refuses_the_client_s_own_records(self):
        """The exemption is for the framework's bookkeeping, not a hole in the gate."""
        with helpers.use_plan(helpers.hr_professional(state="read_only")):
            # WP6 §3.2: the lifecycle guard stops the client's own users; Administrator runs
            # the scheduler and passes.
            from frappe_ticktix.plugins.lifecycle import actors, guard

            with mock.patch.object(actors, "is_client_user", return_value=True):
                with self.assertRaises(frappe.PermissionError):
                    guard.check_write(frappe.get_doc({"doctype": "Employee", "first_name": "Test"}), "before_insert")

    def test_an_installed_app_s_own_logs_are_exempt_too(self):
        """Anything an app itself calls a log is one, so the hook is taken as given."""
        internal = docs.internal_doctypes()
        for doctype in ("Error Log", "Activity Log", "Version", "Email Queue"):
            self.assertIn(doctype, internal, doctype)

        hooked = frappe.get_hooks("default_log_clearing_doctypes") or {}
        self.assertTrue(hooked, "Frappe's own list should be there to read")
        for doctype in hooked:
            if doctype in registry.DOCTYPE_KEYS:
                continue  # placed in a plan: see the next test
            self.assertIn(doctype, internal, doctype)

    def test_a_doctype_we_placed_is_not_excused_by_the_log_list(self):
        """A decision beats a default (BRL-14).

        Frappe lists ``DuckDB Sync`` among the doctypes whose old rows it clears, which was
        enough for the log exemption to wave it through — so every client could have set up
        an analytics sync of their whole database, a v16 feature nobody has placed in a
        plan. It is a configuration a client creates, not a record of something that
        happened, so the placement wins.
        """
        internal = docs.internal_doctypes()
        self.assertIn("DuckDB Sync", frappe.get_hooks("default_log_clearing_doctypes") or {})
        self.assertNotIn("DuckDB Sync", internal)

        # And the other way: one the framework writes itself stays exempt, or a firing
        # webhook would fail on its own log.
        self.assertIn("Webhook Request Log", registry.DOCTYPE_KEYS)
        self.assertIn("Webhook Request Log", internal)

    def test_the_desk_s_own_shape_is_ours_not_the_client_s(self):
        """§3.5: a client who can edit a Desktop Icon can put back what D19 took off."""
        with helpers.use_plan(helpers.hr_professional()):
            for doctype in ("Desktop Icon", "Navbar Settings", "Social Login Key"):
                with self.subTest(doctype=doctype):
                    with self.assertRaises(Exception):
                        docs._guard(frappe.get_doc({"doctype": doctype}), creating=True)

    def test_suspended_is_not_a_data_loss(self):
        """BR-8: export is still available to the client's administrator."""
        with helpers.use_plan(helpers.hr_professional(state="suspended")):
            self.assertTrue(checks.is_suspended())
            self.assertTrue(checks.has_feature("platform.data_export"))
            self.assertIn(
                "frappe.desk.reportview.export_query", request_guard.EXPORT_METHODS
            )


class TestTrials(UnitTestCase):
    """Scenario 11, 12 and 13, and BR-8.1."""

    def test_a_live_trial_looks_like_the_trial_plan(self):
        """TN §2.1: our ERP applies the trial, so the site just sees the trial plan."""
        plan = helpers.hr_workforce(
            trial={
                "product": "hr",
                "plan": "Workforce",
                "previous_plan": "Free",
                "ends_on": "2026-12-15",
                "status": "active",
                "notice_due": False,
            }
        )
        with helpers.use_plan(plan):
            self.assertTrue(checks.has_feature("hr.live_tracking"))
            self.assertTrue(checks.has_feature("payroll.statutory"), "T4: statutory included")
            self.assertIsNotNone(checks.trial())

    def test_an_ended_trial_is_not_live(self):
        plan = helpers.hr_free(
            trial={
                "product": "hr",
                "plan": "Workforce",
                "previous_plan": "Free",
                "ends_on": "2026-12-15",
                "status": "ended",
            }
        )
        with helpers.use_plan(plan):
            self.assertIsNone(checks.trial(), "an ended trial is not a live one")
            self.assertFalse(checks.has_feature("payroll.core"), "T6: features return to Free")

    def test_payroll_window_survives_the_trial(self):
        """T7: a pay period that ended by the trial's last day gets seven more days."""
        plan = helpers.hr_free(
            payroll_finish_until="2026-12-22",
            trial={"product": "hr", "plan": "Workforce", "previous_plan": "Free",
                   "ends_on": "2026-12-15", "status": "ended"},
        )
        with helpers.use_plan(plan):
            # lifecycle.payroll.trial_window_allows, asked by the feature gate
            slip = frappe.get_doc({"doctype": "Salary Slip", "end_date": "2026-11-30"})
            with mock.patch("frappe_ticktix.plugins.lifecycle.payroll.nowdate", return_value="2026-12-20"):
                docs._refuse_if_feature_off(slip)  # must not raise
                late = frappe.get_doc({"doctype": "Salary Slip", "end_date": "2026-12-31"})
                with self.assertRaises(Exception):
                    docs._refuse_if_feature_off(late)
            with mock.patch("frappe_ticktix.plugins.lifecycle.payroll.nowdate", return_value="2026-12-23"):
                with self.assertRaises(Exception):
                    docs._refuse_if_feature_off(slip)


class TestTamperResistance(UnitTestCase):
    """Scenario 10 and BR-15: the client's own System Manager cannot undo this."""

    def test_the_plan_is_not_in_the_clients_database(self):
        """BR-15.1: cached in Redis and in a file outside the client's file area."""
        from frappe_ticktix.plugins.entitlements import plan as plan_module

        path = plan_module._cache_path()
        self.assertNotIn("/public/", path)
        self.assertNotIn("/private/", path)
        self.assertTrue(path.endswith("ticktix/entitlements.json"))

        # And no doctype holds it, which is the part a System Manager could read or edit.
        self.assertFalse(frappe.db.exists("DocType", "Ticktix Plan Cache"))
        self.assertFalse(frappe.db.exists("DocType", "Ticktix Entitlement"))

    def test_hr_settings_gps_is_forced_off_below_workforce(self):
        """Scenario 10: check-ins still store no location, and the attempt is logged."""
        with helpers.use_plan(helpers.hr_professional()):
            hr_settings = frappe.new_doc("HR Settings")
            hr_settings.allow_geolocation_tracking = 1

            settings.enforce(hr_settings)

            self.assertEqual(
                hr_settings.allow_geolocation_tracking,
                0,
                "the plan owns this switch, not the client (BR-15.2)",
            )

    def test_the_location_fields_are_stripped_whatever_the_setting_says(self):
        """BR-5.2: the real defence. The check-in succeeds; no location is kept."""
        with helpers.use_plan(helpers.hr_professional()):
            checkin = frappe.get_doc(
                {
                    "doctype": "Employee Checkin",
                    "latitude": 12.9716,
                    "longitude": 77.5946,
                }
            )
            docs._strip_gated_fields(checkin)

            self.assertIsNone(checkin.latitude)
            self.assertIsNone(checkin.longitude)

    def test_the_location_fields_are_kept_on_workforce(self):
        with helpers.use_plan(helpers.hr_workforce()):
            checkin = frappe.get_doc(
                {
                    "doctype": "Employee Checkin",
                    "latitude": 12.9716,
                    "longitude": 77.5946,
                }
            )
            docs._strip_gated_fields(checkin)

            self.assertEqual(checkin.latitude, 12.9716)
            self.assertEqual(checkin.longitude, 77.5946)

    def test_the_plan_sets_the_tracking_frequency_not_the_client(self):
        """D6: the plan decides how often a location is reported."""
        plan = helpers.hr_workforce()
        plan.payload["limits"]["hr.geo_interval_balanced_ms"] = {
            "value": 60000,
            "behaviour": "unlimited",
        }
        with helpers.use_plan(plan):
            tracking = frappe.new_doc("Location Tracking Settings")
            tracking.balanced_time_interval_ms = 1000  # the client asking for every second

            settings.enforce(tracking)

            self.assertEqual(tracking.balanced_time_interval_ms, 60000)

    def test_a_role_alone_does_not_make_someone_ticktix_staff(self):
        """TN §2.2: a client's System Manager can assign themselves any role.

        Administrator stays with Ticktix (D21, D62) but is never staff (PO-4).
        """
        with helpers.use_plan(helpers.hr_free(staff=["someone@ticktix.com"])):
            self.assertFalse(checks.is_staff("Administrator"))


class TestFreeze(UnitTestCase):
    """Scenario 6 and D13: a downgrade never deletes anything."""

    def test_the_frozen_field_exists_on_the_capped_doctypes(self):
        for doctype in ("Employee", "Asset"):
            self.assertTrue(
                frappe.get_meta(doctype).has_field(freeze.FROZEN),
                f"{doctype} needs the frozen flag for a downgrade to work (D13)",
            )

    def test_a_frozen_asset_is_read_only_not_deleted(self):
        with helpers.use_plan(helpers.hr_free()):
            asset = frappe.get_doc({"doctype": "Asset", freeze.FROZEN: 1})
            asset.name = "frozen-test"
            with self.assertRaises(frappe.PermissionError):
                freeze.asset_guard(asset, "on_trash")

    def test_an_unfrozen_asset_is_untouched(self):
        with helpers.use_plan(helpers.hr_free()):
            asset = frappe.get_doc({"doctype": "Asset", freeze.FROZEN: 0})
            freeze.asset_guard(asset, "validate")  # must not raise


class TestMessages(UnitTestCase):
    """Appendix B: one consistent message, never a technical error (BR-5.5)."""

    def test_a_refused_feature_names_it_and_who_to_ask(self):
        from frappe_ticktix.plugins.entitlements import messages

        with helpers.use_plan(helpers.hr_professional()):
            user_message = messages.feature_refused("hr.live_tracking", is_admin=False)
            self.assertIn("Live location tracking", user_message)
            self.assertIn("administrator", user_message)
            self.assertNotIn("hr.live_tracking", user_message, "never show a key to a user")

            admin_message = messages.feature_refused("hr.live_tracking", is_admin=True)
            self.assertIn("Live location tracking", admin_message)
            self.assertIn("Workforce", admin_message, "name the plan that has it (M2)")
            self.assertIn("support@example.com", admin_message)

    def test_messages_use_british_spelling(self):
        """Appendix B.1: standard in both India and the UK."""
        from frappe_ticktix.plugins.entitlements import messages

        everything = " ".join(
            list(messages.ON_SCREEN.values())
            + [text for _, text in messages.BANNERS.values()]
            + [e["subject"] + e["body"] for e in messages.EMAILS.values()]
        )
        for american in ("organization", "cancelation", "authorize", "licenses"):
            self.assertNotIn(american, everything.lower())

    def test_messages_avoid_the_words_we_said_to_avoid(self):
        """Appendix B.1: kindly, revert, do the needful, prepone, updation."""
        from frappe_ticktix.plugins.entitlements import messages

        everything = " ".join(
            list(messages.ON_SCREEN.values())
            + [text for _, text in messages.BANNERS.values()]
            + [e["subject"] + e["body"] for e in messages.EMAILS.values()]
        ).lower()
        for word in ("kindly", "do the needful", "prepone", "updation", "revert"):
            self.assertNotIn(word, everything)

    def test_no_message_names_the_brand_or_a_domain(self):
        """Appendix B.1: both may change, so every text uses {brand} (TN §7.7)."""
        from frappe_ticktix.plugins.entitlements import messages

        everything = " ".join(
            list(messages.ON_SCREEN.values())
            + [text for _, text in messages.BANNERS.values()]
            + [e["subject"] + e["body"] for e in messages.EMAILS.values()]
            + list(messages.OTHER_TEXTS.values())
        )
        for literal in ("Ticktix", "Facilitix", "facilitix.app", "ticktix.com"):
            self.assertNotIn(literal, everything, f"use a placeholder, not {literal!r}")

    def test_no_message_prints_an_exclamation_mark(self):
        """Appendix B.1 tone: plain, polite and direct."""
        from frappe_ticktix.plugins.entitlements import messages

        everything = " ".join(
            list(messages.ON_SCREEN.values())
            + [text for _, text in messages.BANNERS.values()]
            + [e["subject"] + e["body"] for e in messages.EMAILS.values()]
        )
        self.assertNotIn("!", everything)


class TestRegistryIntegrity(UnitTestCase):
    """The registry is the contract. If it is wrong, every gate is wrong."""

    def test_every_doctype_and_endpoint_is_placed(self):
        """BRL-14: the upgrade check must be clean."""
        from frappe_ticktix.plugins.entitlements import upgrade_check

        found = upgrade_check.find()
        self.assertEqual(
            found["doctypes"],
            [],
            "an unplaced doctype is off for every client, so place it deliberately",
        )
        self.assertEqual(found["methods"], [])

    def test_no_feature_key_names_a_plan(self):
        """BR-1.4 and BRL-11: features are named for what they do."""
        plan_words = ("free", "starter", "professional", "workforce", "standard", "enterprise")
        for feature in registry.FEATURES:
            for word in plan_words:
                self.assertNotIn(
                    word,
                    feature.key.lower().split("."),
                    f"{feature.key} is named after a plan, so repackaging would break it",
                )

    def test_every_dependency_points_at_a_real_key(self):
        for feature in registry.FEATURES:
            if feature.requires_feature:
                self.assertIn(feature.requires_feature, registry.FEATURES_BY_KEY, feature.key)

    def test_every_product_meter_is_a_real_meter(self):
        for product in registry.PRODUCTS:
            self.assertIn(product.meter, registry.METERS_BY_KEY, product.code)

    def test_every_meter_has_a_written_definition(self):
        """BR-3: one written definition, the same wording everywhere."""
        for meter in registry.METERS:
            self.assertTrue(meter.definition.strip(), meter.key)
            self.assertGreater(len(meter.definition), 40, f"{meter.key} needs a real definition")

    def test_every_meter_has_a_counter(self):
        from frappe_ticktix.plugins.entitlements.meters import counters

        for meter in registry.METERS:
            self.assertIn(meter.key, counters.COUNTERS, f"{meter.key} is not counted")

    def test_always_on_keys_are_the_ones_the_website_promises(self):
        """F2: single sign-on, the Android app and full export are never restricted."""
        self.assertIn("platform.sso", registry.ALWAYS_ON)
        self.assertIn("platform.mobile_app", registry.ALWAYS_ON)
        self.assertIn("platform.data_export", registry.ALWAYS_ON)
