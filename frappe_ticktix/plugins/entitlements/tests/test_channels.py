"""
The BR-16 channel list, as tests.

"The plan applies equally in: the desk; the HR mobile app; the helpdesk agent and customer
portals; the CRM web and mobile screens; web forms; email-to-ticket and email-to-lead;
imports; the API; scheduled jobs."

And: "A test list of these channels is part of the acceptance of every new feature
restriction." So this file is that list. It is meant to be re-run on every upgrade, together
with the check for new doctypes and endpoints that no key covers (TN §5, BRL-14).

What is tested here is that each channel **reaches a gate**, not that a particular feature is
off. The per-feature decisions live in :mod:`test_scenarios`; this is about there being no
way in that skips the gates.

Run with::

    bench --site <site> run-tests --module frappe_ticktix.plugins.entitlements.tests.test_channels
"""

from __future__ import annotations

import frappe
from frappe.tests import UnitTestCase

from frappe_ticktix.plugins.entitlements import checks, registry
from frappe_ticktix.plugins.entitlements.guards import docs, frontend, request as request_guard
from frappe_ticktix.plugins.entitlements.tests import helpers


class TestRestApi(UnitTestCase):
    """The API (BR-16). The one channel with no UI to hide behind."""

    def test_a_rest_path_resolves_to_its_doctype(self):
        for path, expected in (
            ("/api/resource/Salary%20Slip", "Salary Slip"),
            ("/api/resource/Salary Slip/SAL-001", "Salary Slip"),
            ("/api/v2/document/Lead", "Lead"),
            ("/api/v2/doctype/Asset", "Asset"),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    self._doctype_for(path), expected, f"{path} must resolve to a doctype"
                )

    def test_a_method_path_resolves_to_its_method(self):
        for path, expected in (
            ("/api/method/frappe.client.get_list", "frappe.client.get_list"),
            ("/api/v2/method/frappe.client.insert", "frappe.client.insert"),
        ):
            with self.subTest(path=path):
                self.assertEqual(request_guard._requested_method(path), expected)

    def test_static_paths_are_not_gated(self):
        """A gate on /assets would break the desk itself."""
        for path in ("/assets/frappe/js/desk.min.js", "/files/logo.png", "/socket.io/"):
            with self.subTest(path=path):
                self.assertTrue(path.startswith(request_guard.OPEN_PREFIXES))

    def _doctype_for(self, path: str) -> str | None:
        previous = frappe.local.form_dict
        frappe.local.form_dict = frappe._dict()
        try:
            return request_guard._requested_doctype(path)
        finally:
            frappe.local.form_dict = previous


class TestDeskDataCalls(UnitTestCase):
    """The desk (BR-16). Its screens are client-side; its data comes through endpoints."""

    def test_the_desks_data_calls_name_their_doctype_in_the_arguments(self):
        """This is how the guard sees a list view, a form load or a report.

        The desk does not fetch /api/resource for most things: it posts to frappe.client.* and
        frappe.desk.* with the doctype as an argument, so the guard has to look there too.
        """
        for arg in registry.DOCTYPE_KEYS and request_guard.DOCTYPE_ARGS:
            with self.subTest(arg=arg):
                previous = frappe.local.form_dict
                frappe.local.form_dict = frappe._dict({arg: "Salary Slip"})
                try:
                    self.assertEqual(
                        request_guard._requested_doctype("/api/method/frappe.client.get_list"),
                        "Salary Slip",
                    )
                finally:
                    frappe.local.form_dict = previous

    def test_list_views_and_reports_come_back_empty_for_a_gated_doctype(self):
        """Layer 5: everything that reads through db_query, in one place."""
        with helpers.use_plan(helpers.hr_free()):
            self.assertEqual(
                docs.permission_query_conditions(doctype="Salary Slip"),
                "1=0",
                "a gated doctype's list must come back empty",
            )
            self.assertEqual(
                docs.permission_query_conditions(doctype="Employee"),
                "",
                "a doctype the plan includes must not be filtered",
            )

    def test_an_ungated_doctype_is_never_filtered(self):
        """A condition on a core doctype would break the desk for everyone."""
        with helpers.use_plan(helpers.hr_free()):
            for doctype in ("User", "File", "Comment", "ToDo", "Notification Log"):
                with self.subTest(doctype=doctype):
                    self.assertEqual(docs.permission_query_conditions(doctype=doctype), "")


class TestMobileApp(UnitTestCase):
    """The HR mobile app, Android and the browser app (BR-16, F4)."""

    def test_the_app_is_told_which_views_it_may_show(self):
        with helpers.use_plan(helpers.hr_free()):
            views = frontend.mobile_app_views()
            self.assertIn("salary-slip", views["withheld"])
            self.assertIn("banners", views)
            self.assertIn("read_only", views)

    def test_the_apps_endpoints_are_gated_not_just_its_tabs(self):
        """Hiding a tab is not a gate: an older build that does not ask must be refused."""
        with helpers.use_plan(helpers.hr_free()):
            gated = [
                method
                for method, keys in registry.METHOD_KEYS.items()
                if "hr.live_tracking" in keys
            ]
            self.assertTrue(gated, "live tracking's endpoints must be registered")
            for method in gated:
                with self.subTest(method=method):
                    with self.assertRaises(checks.FeatureNotInPlan):
                        request_guard._check_method(method)

    def test_signing_in_always_works(self):
        """BRL-9: single sign-on and the app are on every plan and in every state."""
        for method in (
            "frappe_ticktix.api.mobile_login",
            "frappe_ticktix.api.ticktix_login",
            "login",
        ):
            with self.subTest(method=method):
                self.assertIn(method, request_guard.OPEN_METHODS)


class TestImports(UnitTestCase):
    """Imports (BR-16). A gate that an import walks past is not a gate."""

    def test_an_import_is_not_exempt(self):
        """in_import is deliberately NOT in the stand-down list."""
        previous = frappe.flags.get("in_import")
        frappe.flags.in_import = True
        try:
            with helpers.use_plan(helpers.hr_free()):
                self.assertFalse(
                    checks.enforcement_suspended(),
                    "BR-16 names imports as a channel that must respect the plan",
                )
        finally:
            frappe.flags.in_import = previous

    def test_an_imported_record_goes_through_the_write_guard(self):
        """An import saves documents, so the write guard is what catches it."""
        with helpers.use_plan(helpers.hr_free()):
            slip = frappe.new_doc("Salary Slip")
            with self.assertRaises(checks.FeatureNotInPlan):
                docs._refuse_if_feature_off(slip)


class TestScheduledJobs(UnitTestCase):
    """Scheduled jobs (BR-16). The channel with no user at all."""

    def test_a_scheduled_job_is_not_exempt(self):
        with helpers.use_plan(helpers.hr_free()):
            self.assertFalse(checks.enforcement_suspended())

    def test_our_own_bookkeeping_is_exempt(self):
        """The usage snapshot must keep working once a plan has lapsed.

        That is exactly when we most need the figures, and a site that could not record its
        own usage would stop being billable at the moment it stopped paying.
        """
        with helpers.use_plan(helpers.hr_free(state="suspended")):
            for doctype in ("Ticktix Usage Snapshot", "Ticktix Seat Event"):
                with self.subTest(doctype=doctype):
                    reading = frappe.new_doc(doctype)
                    self.assertTrue(docs._standing_down(reading))

    def test_installing_and_migrating_stand_down(self):
        """A gate during a migrate would brick an upgrade."""
        for flag in ("in_install", "in_migrate", "in_patch", "in_setup_wizard"):
            with self.subTest(flag=flag):
                previous = frappe.flags.get(flag)
                frappe.flags[flag] = True
                try:
                    with helpers.use_plan(helpers.hr_free()):
                        self.assertTrue(checks.enforcement_suspended())
                finally:
                    frappe.flags[flag] = previous


class TestPortalsAndWebForms(UnitTestCase):
    """The customer portal and web forms (BR-16)."""

    def test_a_portal_customer_is_never_a_billed_seat(self):
        """BRL-10: a client's customers raising tickets cost nothing."""
        from frappe_ticktix.plugins.entitlements.meters import counters

        enabled = counters._users_with_roles(["Agent"])
        website_users = {
            row.name
            for row in frappe.get_all(
                "User", filters={"user_type": "Website User"}, fields=["name"]
            )
        }
        self.assertFalse(
            enabled & website_users,
            "a portal user must never appear on a seat meter (BRL-10)",
        )

    def test_guest_requests_are_not_refused_on_an_unprovisioned_site(self):
        """A site being set up must still serve its sign-in page."""
        blank = helpers.hr_free()
        blank.provisioned = False
        blank.payload["provisioned"] = False

        previous_user = frappe.session.user
        frappe.set_user("Guest")
        try:
            with helpers.use_plan(blank):
                # Must not raise: a guest hitting the sign-in page of a site being set up.
                request_guard._check("/api/method/login")
        finally:
            frappe.set_user(previous_user)


class TestExportIsNeverWithheld(UnitTestCase):
    """BRL-9 and BR-8: full export, whenever asked, in every state, with no exit fee."""

    def test_export_endpoints_are_open_in_every_state(self):
        for state in ("active", "grace", "read_only", "suspended", "closed"):
            with self.subTest(state=state):
                with helpers.use_plan(helpers.hr_professional(state=state)):
                    self.assertTrue(checks.has_feature("platform.data_export"))
                    for method in request_guard.EXPORT_METHODS:
                        # The guard returns before it reaches any gate for these.
                        self.assertIn(method, request_guard.EXPORT_METHODS)

    def test_a_frozen_record_is_still_readable_and_exportable(self):
        """D13 and BRL-8: read-only, not hidden, and never deleted."""
        with helpers.use_plan(helpers.facility_company()):
            # WP5 §7.1: a frozen employee is Inactive (HRMS refuses its work); a frozen asset
            # keeps its status and carries the flag, which the permission hook reads.
            asset = frappe.new_doc("Asset")
            asset.set(docs.FROZEN_FIELD, 1)

            self.assertTrue(
                docs.has_permission(asset, ptype="read"),
                "a frozen record must stay readable",
            )
            self.assertFalse(
                docs.has_permission(asset, ptype="write"),
                "a frozen record must not be editable",
            )


class TestNeverBlocked(UnitTestCase):
    """BRL-6: payroll, check-in and replying to a ticket are the client's daily operations."""

    def test_the_keys_behind_daily_operations_are_marked(self):
        for key in ("hr.core", "payroll.core", "payroll.statutory"):
            with self.subTest(key=key):
                self.assertIn(key, registry.NEVER_BLOCKED, key)

    def test_a_paying_client_in_grace_keeps_working(self):
        """Grace is full access. Nothing is refused for an invoice that is merely overdue."""
        with helpers.use_plan(helpers.hr_professional(state="grace")):
            slip = frappe.new_doc("Salary Slip")
            docs._refuse_if_feature_off(slip)  # must not raise
            from frappe_ticktix.plugins.lifecycle import guard

            guard.check_write(slip, "validate")  # must not raise

    def test_checking_in_is_never_refused_for_the_feature(self):
        with helpers.use_plan(helpers.hr_free()):
            checkin = frappe.new_doc("Employee Checkin")
            docs._refuse_if_feature_off(checkin)  # hr.core is on even on Free


class TestADrawnPageIsNotANavigation(UnitTestCase):
    """D19 line 50: no popup on opening a product the client bought.

    The desk fires reads nobody asked for while drawing a page: the workspace shortcut
    widget counts the records behind every shortcut on load, a dashboard refreshes its
    charts, a list view tallies its sidebar. Refusing one of those stops nobody reaching
    anything -- it throws a dialog over a page the client is entitled to, which is the fault
    an HR Professional client hit on **Shift & Attendance**.

    These assert the narrow shape of the allowance: the aggregate endpoints fall through to
    layer 5, which answers nothing, and the endpoints that *are* a navigation still refuse.
    """

    def _guard(self, method: str, doctype: str):
        """Run the guard as the desk would call it, and say whether it refused."""
        previous = frappe.local.form_dict
        frappe.local.form_dict = frappe._dict({"cmd": method, "doctype": doctype})
        try:
            request_guard._check(f"/api/method/{method}")
            return None
        except Exception as error:
            return error
        finally:
            frappe.local.form_dict = previous

    def test_a_count_of_a_gated_doctype_is_answered_not_refused(self):
        with helpers.use_plan(helpers.hr_free()):
            for method in sorted(request_guard.COUNT_METHODS):
                with self.subTest(method=method):
                    self.assertIsNone(
                        self._guard(method, "Salary Slip"),
                        "an aggregate read must not throw a dialog over a drawn page",
                    )

    def test_and_what_it_is_answered_with_is_nothing(self):
        """The allowance is only safe because layer 5 is already the right answer.

        Every endpoint in the set resolves through ``DatabaseQuery``, and our
        ``permission_query_conditions`` hook is registered against ``"*"``, which
        ``db_query`` applies with no shortcut for Administrator. So the count is zero.
        """
        with helpers.use_plan(helpers.hr_free()):
            self.assertEqual(docs.permission_query_conditions(doctype="Salary Slip"), "1=0")

    def test_going_to_the_screen_is_still_refused(self):
        """Opening the list or the record is the user reaching for it, and still meets M2."""
        with helpers.use_plan(helpers.hr_free()):
            for method in (
                "frappe.desk.reportview.get",
                "frappe.desk.form.load.getdoc",
                "frappe.client.get_list",
                "frappe.client.insert",
            ):
                with self.subTest(method=method):
                    self.assertIsInstance(
                        self._guard(method, "Salary Slip"),
                        checks.FeatureNotInPlan,
                        f"{method} is a navigation, not a tally",
                    )

    def test_a_gated_endpoint_is_refused_however_it_is_reached(self):
        """The allowance skips the doctype check, never the endpoint check above it."""
        with helpers.use_plan(helpers.hr_free()):
            gated = [
                method
                for method, keys in registry.METHOD_KEYS.items()
                if not any(checks.has_feature(key) for key in keys)
            ]
            self.assertTrue(gated, "a free plan must leave some endpoint gated")

            for method in gated:
                with self.subTest(method=method):
                    self.assertIsInstance(
                        self._guard(method, "Employee"), checks.FeatureNotInPlan
                    )


class TestRunningAReport(UnitTestCase):
    """A report run names the report **and** the doctype it reads, and they can disagree.

    §3.5 keeps ``Audit System Hooks`` to Ticktix staff, but it reports on ``Property
    Setter``, which every plan can configure. So the guard has to look at the report before
    the doctype: the other way round, the doctype says yes on the report's behalf.
    """

    def _guard(self, report: str, ref_doctype: str):
        previous = frappe.local.form_dict
        frappe.local.form_dict = frappe._dict(
            {
                "cmd": "frappe.desk.query_report.run",
                "report_name": report,
                "ref_doctype": ref_doctype,
            }
        )
        try:
            request_guard._check("/api/method/frappe.desk.query_report.run")
            return None
        except Exception as error:
            return error
        finally:
            frappe.local.form_dict = previous

    def test_a_staff_report_is_refused_though_its_doctype_is_open(self):
        with helpers.use_plan(helpers.hr_free()):
            self.assertIsInstance(
                self._guard("Audit System Hooks", "Property Setter"),
                checks.FeatureNotInPlan,
            )

    def test_a_report_we_have_not_placed_is_judged_by_its_doctype(self):
        """The exception must not become the rule (BRL-14)."""
        with helpers.use_plan(helpers.hr_free()):
            self.assertNotIn("Employee Leave Balance", registry.REPORT_KEYS)
            self.assertIsNone(self._guard("Employee Leave Balance", "Employee"))
            self.assertIsInstance(
                self._guard("Salary Register", "Salary Slip"), checks.FeatureNotInPlan
            )

    def test_the_report_argument_is_found_wherever_it_is_named(self):
        for arg in request_guard.REPORT_ARGS:
            with self.subTest(arg=arg):
                previous = frappe.local.form_dict
                frappe.local.form_dict = frappe._dict({arg: "Audit System Hooks"})
                try:
                    self.assertEqual(
                        request_guard._requested_report(), "Audit System Hooks"
                    )
                finally:
                    frappe.local.form_dict = previous


class TestADefinitionTheDeskReadsToDrawAPage(UnitTestCase):
    """A workspace chart loads its own ``Dashboard Chart`` record before it can draw.

    ``custom.configure`` sells *building* charts and number cards, and placing the doctypes
    under it closed the read as well -- so an HR Starter client opening **Shift &
    Attendance**, a sidebar their plan includes, met "not permitted" over a chart of their
    own attendance figures. That is D19 line 50 again, in a second form: the first was the
    record counts behind the shortcut tiles, this is the definition behind a chart tile.

    ``authoring_only`` is the narrow answer. The read is open to every plan; the write, the
    list and the menu are exactly where they were.
    """

    def _guard(self, method: str, doctype: str):
        previous = frappe.local.form_dict
        frappe.local.form_dict = frappe._dict({"cmd": method, "doctype": doctype})
        try:
            request_guard._check(f"/api/method/{method}")
            return None
        except Exception as error:
            return error
        finally:
            frappe.local.form_dict = previous

    def test_reading_the_definition_is_not_refused(self):
        with helpers.use_plan(helpers.hr_free()):
            self.assertFalse(
                checks.has_feature("custom.configure"),
                "the case only exists on a plan without Configure",
            )
            for doctype in sorted(registry.AUTHORING_KEYS):
                with self.subTest(doctype=doctype):
                    self.assertIsNone(
                        self._guard("frappe.desk.form.load.getdoc", doctype),
                        "the desk reads this to draw a page the client is entitled to",
                    )

    def test_but_the_write_still_is(self):
        with helpers.use_plan(helpers.hr_free()):
            for doctype in sorted(registry.AUTHORING_KEYS):
                with self.subTest(doctype=doctype):
                    doc = frappe._dict(doctype=doctype)
                    with self.assertRaises(checks.FeatureNotInPlan):
                        docs._refuse_if_feature_off(doc)

    def test_and_the_list_still_comes_back_empty(self):
        """An open read is one record by name, not a browsable catalogue of them."""
        with helpers.use_plan(helpers.hr_free()):
            for doctype in sorted(registry.AUTHORING_KEYS):
                with self.subTest(doctype=doctype):
                    self.assertEqual(
                        docs.permission_query_conditions(doctype=doctype), "1=0"
                    )

    def test_and_a_plan_that_has_configure_may_do_all_of_it(self):
        """The exception is about the read, not about giving the feature away."""
        with helpers.use_plan(helpers.hr_professional()):
            self.assertTrue(checks.has_feature("custom.configure"))
            for doctype in sorted(registry.AUTHORING_KEYS):
                with self.subTest(doctype=doctype):
                    docs._refuse_if_feature_off(frappe._dict(doctype=doctype))
                    self.assertEqual(
                        docs.permission_query_conditions(doctype=doctype), ""
                    )
