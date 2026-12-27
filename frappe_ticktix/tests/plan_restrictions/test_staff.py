"""
WP1 staff tests S1 to S10 (build spec WP1 §11), plus the guard on the staff identity (§7.1).

The Zitadel token is mocked; there is no network. Commits inside the code under test are
patched out, so each test's records roll back with it.
"""

from __future__ import annotations

import base64
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from frappe_ticktix.plugins.authentication import login_callback
from frappe_ticktix.plugins.entitlements import access_log, checks, company_admin, staff
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.entitlements.tests.test_security_fixes import signed_in_as

STAFF_ORG = "ORG-TICKTIX"
CLIENT_ORG = "ORG-CLIENT"
SUB = "staff-sub-001"
STAFF_EMAIL = "w1.staff@ticktix.example"
CLIENT_USER = "w1.client.admin@example.com"


def _row(**kw):
    row = {"zitadel_id": SUB, "email": STAFF_EMAIL, "level": "support", "via": "India Support", "valid_until": None}
    row.update(kw)
    return row


def _plan(rows=None, *, age=timedelta(0), features=("hr.core",)):
    plan = helpers.build_plan(
        products={"hr": {"plan": "professional", "plan_label": "Professional", "meter": "hr.employees"}},
        features=list(features),
        staff=[_row()] if rows is None else rows,
        staff_org_id=STAFF_ORG,
    )
    plan.fetched_at = datetime.now(timezone.utc) - age
    return plan


def _token(**kw):
    token = {"sub": SUB, "email": STAFF_EMAIL, "given_name": "Ravi", staff.ORG_CLAIM: STAFF_ORG}
    token.update(kw)
    return token


def _state(**kw):
    return base64.b64encode(json.dumps({"token": "t", "staff": 1, **kw}).encode()).decode()


@contextmanager
def _signing_in():
    """Stand in for Frappe's login manager and the post-login redirect, and keep the
    transaction open so the test's records roll back."""
    manager = SimpleNamespace(login_as=lambda user: frappe.set_user(user))
    with (
        mock.patch.object(frappe.local, "login_manager", manager, create=True),
        mock.patch("frappe.utils.oauth.redirect_post_login"),
        mock.patch.object(frappe.db, "commit"),
        mock.patch.object(staff.client, "enqueue_post") as posted,
        # The real provisioner runs; reading the IdP config is its first step after the
        # staff check, so this is never called if the staff check returns early.
        mock.patch("frappe_ticktix.config.config_manager.get_auth_config") as provisioned,
    ):
        yield SimpleNamespace(posted=posted, provisioned=provisioned)
    frappe.set_user("Administrator")


def _refused_reason() -> str:
    """The text of the page ``respond_as_web_page`` built."""
    return str(getattr(frappe.local, "message", "") or "")


def _ensure_client_admin():
    if not frappe.db.exists("User", CLIENT_USER):
        user = frappe.get_doc(
            {"doctype": "User", "email": CLIENT_USER, "first_name": "Client", "send_welcome_email": 0}
        )
        for role in ("System Manager",):
            user.append("roles", {"role": role})
        user.insert(ignore_permissions=True)
    return CLIENT_USER


def _staff_user(enabled=1):
    """A staff member's local user, as an earlier sign-in would have left it."""
    with mock.patch(
        "frappe_ticktix.plugins.authentication.zitadel_provisioner.auto_provision_user"
    ):
        frappe.flags.ticktix_staff_provisioning = True
        try:
            doc = frappe.get_doc(
                {
                    "doctype": "User",
                    "email": STAFF_EMAIL,
                    "first_name": "Ravi",
                    "send_welcome_email": 0,
                    "enabled": enabled,
                    staff.STAFF_FIELD: SUB,
                }
            )
            doc.append("roles", {"role": "System Manager"})
            doc.insert(ignore_permissions=True)
        finally:
            frappe.flags.ticktix_staff_provisioning = False
    return doc.name


class StaffTestCase(IntegrationTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response = frappe._dict()
        frappe.local.message = ""

    def tearDown(self):
        # IntegrationTestCase rolls back once per class; each test here starts clean.
        frappe.set_user("Administrator")
        frappe.db.rollback()


class TestStaffSignIn(StaffTestCase):
    def test_s1_ticktix_org_on_the_list_in_dates_signs_in(self):
        with helpers.use_plan(_plan()), _signing_in() as calls:
            staff.complete_staff_login(_token(), _state())

            user = frappe.db.get_value("User", {staff.STAFF_FIELD: SUB}, "name")
            self.assertEqual(user, STAFF_EMAIL)
            self.assertEqual(frappe.session.user, STAFF_EMAIL)
            self.assertTrue(checks.is_staff(), "the verified subject is in the session")

            roles = set(frappe.get_roles(STAFF_EMAIL))
            self.assertIn("System Manager", roles)
            self.assertIn("HR Manager", roles, "Support gets the roles of the products bought")
            self.assertNotIn("Accounts Manager", roles, "but not the products not bought")

            calls.provisioned.assert_not_called()
            rows = frappe.get_all(access_log.LOG, filters={"staff_user": STAFF_EMAIL}, fields=["action", "via", "level"])
            self.assertIn({"action": "Sign in", "via": "India Support", "level": "Support"}, rows)

    def test_s1_platform_level_gets_every_role_but_administrator(self):
        with helpers.use_plan(_plan([_row(level="platform")])), _signing_in():
            staff.complete_staff_login(_token(), _state())
            roles = set(frappe.get_roles(STAFF_EMAIL))
            self.assertIn("Accounts Manager", roles)
            self.assertNotIn("Administrator", roles)

    def test_s3_a_subject_not_on_the_list_is_refused_and_reported(self):
        with helpers.use_plan(_plan()), _signing_in() as calls:
            staff.complete_staff_login(_token(sub="someone-else"), _state())
            self.assertEqual(frappe.local.response.get("http_status_code"), 403)
            self.assertIn("not on this site's staff list", _refused_reason())
            self.assertFalse(frappe.db.exists("User", STAFF_EMAIL))
            calls.posted.assert_called_once()
            self.assertEqual(calls.posted.call_args.args[0], "report_event")
            self.assertEqual(calls.posted.call_args.args[1]["reason"], "not_on_list")

    def test_a_token_from_another_organisation_is_refused(self):
        with helpers.use_plan(_plan()), _signing_in():
            staff.complete_staff_login(_token(**{staff.ORG_CLAIM: CLIENT_ORG}), _state())
            self.assertIn("not in the Ticktix organisation", _refused_reason())
            self.assertFalse(frappe.db.exists("User", STAFF_EMAIL))

    def test_s4_a_row_past_its_valid_until_is_refused(self):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        with helpers.use_plan(_plan([_row(valid_until=past)])), _signing_in():
            staff.complete_staff_login(_token(), _state())
            self.assertIn("access to this site has ended", _refused_reason())

    def test_s5_a_staff_list_five_hours_old_is_refused(self):
        with helpers.use_plan(_plan(age=timedelta(hours=5))), _signing_in():
            staff.complete_staff_login(_token(), _state())
            self.assertIn("staff list is out of date", _refused_reason())
            self.assertTrue(checks.has_feature("hr.core"), "client users are not affected")

    def test_a_client_user_with_the_staff_email_is_never_taken_over(self):
        frappe.get_doc(
            {"doctype": "User", "email": STAFF_EMAIL, "first_name": "Planted", "send_welcome_email": 0}
        ).insert(ignore_permissions=True)
        with helpers.use_plan(_plan()), _signing_in():
            staff.complete_staff_login(_token(), _state())
            self.assertIn("a client user already has your email", _refused_reason())
            self.assertNotEqual(frappe.session.user, STAFF_EMAIL)


class TestNormalSignInOrganisationCheck(StaffTestCase):
    """S2: a Ticktix staff token on the client's own sign-in is refused (§7.5)."""

    def test_s2_a_staff_token_on_the_client_sign_in_is_refused_and_not_bound_by_email(self):
        _ensure_client_admin()
        token = _token(email=CLIENT_USER)  # a staff account carrying a client user's email
        auth_config = {"ticktix_org_id": CLIENT_ORG, "ticktix_admin_email": "facilitix@ticktix.com"}
        manager = SimpleNamespace(get_auth_config=lambda: auth_config)
        with (
            mock.patch.object(frappe.local, "form_dict", frappe._dict(code="c", state=""), create=True),
            mock.patch.object(login_callback, "get_ticktix_user_info_from_code", return_value=(token, None)),
            mock.patch.object(login_callback, "get_config_manager", return_value=manager),
            mock.patch.object(login_callback, "rebind_social_login_by_email") as rebind,
            mock.patch("frappe.utils.oauth.login_oauth_user") as login,
        ):
            login_callback.handle_ticktix_oauth()
        self.assertEqual(frappe.local.response.get("http_status_code"), 403)
        rebind.assert_not_called()
        login.assert_not_called()

    def test_an_account_in_the_sites_own_organisation_goes_on(self):
        _ensure_client_admin()
        token = _token(email=CLIENT_USER, **{staff.ORG_CLAIM: CLIENT_ORG})
        auth_config = {"ticktix_org_id": CLIENT_ORG, "ticktix_admin_email": "facilitix@ticktix.com"}
        manager = SimpleNamespace(get_auth_config=lambda: auth_config)
        with (
            mock.patch.object(frappe.local, "form_dict", frappe._dict(code="c", state=""), create=True),
            mock.patch.object(login_callback, "get_ticktix_user_info_from_code", return_value=(token, None)),
            mock.patch.object(login_callback, "get_config_manager", return_value=manager),
            mock.patch.object(login_callback, "rebind_social_login_by_email", return_value=CLIENT_USER),
            mock.patch("frappe.utils.oauth.login_oauth_user") as login,
        ):
            login_callback.handle_ticktix_oauth()
        login.assert_called_once()


class TestLeavers(StaffTestCase):
    def test_s4_s6_removed_from_the_list_disables_and_signs_out_never_deletes(self):
        user = _staff_user()
        with (
            helpers.use_plan(_plan(rows=[])),
            mock.patch("frappe.sessions.clear_sessions") as cleared,
            mock.patch.object(frappe.db, "commit"),
        ):
            self.assertEqual(staff.enforce_staff(), 1)
        self.assertTrue(frappe.db.exists("User", user), "never deleted")
        self.assertEqual(frappe.db.get_value("User", user, "enabled"), 0)
        cleared.assert_called_once_with(user=user, force=True)
        self.assertTrue(frappe.db.exists(access_log.LOG, {"staff_user": user, "action": "Sign out"}))

    def test_still_on_the_list_is_left_alone(self):
        user = _staff_user()
        with helpers.use_plan(_plan()), mock.patch("frappe.sessions.clear_sessions") as cleared:
            self.assertEqual(staff.enforce_staff(), 0)
        self.assertEqual(frappe.db.get_value("User", user, "enabled"), 1)
        cleared.assert_not_called()

    def test_a_staff_session_whose_person_is_no_longer_staff_is_ended(self):
        user = _staff_user()
        with (
            helpers.use_plan(_plan(rows=[])),
            mock.patch("frappe.sessions.clear_sessions"),
            mock.patch.object(frappe.db, "commit"),
        ):
            with signed_in_as(user, staff_subject=SUB, in_request=True):
                with self.assertRaises(frappe.AuthenticationError):
                    staff.check_staff_request()
        self.assertEqual(frappe.db.get_value("User", user, "enabled"), 0)


class TestAccessLog(StaffTestCase):
    def test_s7_staff_changes_are_logged_with_the_document(self):
        user = _staff_user()
        with helpers.use_plan(_plan()), signed_in_as(user, staff_subject=SUB, in_request=True):
            todo = frappe.get_doc({"doctype": "ToDo", "description": "staff edit"}).insert(ignore_permissions=True)
            todo.description = "changed"
            todo.save(ignore_permissions=True)
        actions = frappe.get_all(
            access_log.LOG,
            filters={"staff_user": user, "ref_doctype": "ToDo", "ref_name": todo.name},
            pluck="action",
        )
        self.assertEqual(sorted(actions), ["Create", "Edit"], "one Create, not Create and Edit")

    def test_a_client_users_changes_are_not_logged(self):
        _ensure_client_admin()
        with helpers.use_plan(_plan()), signed_in_as(CLIENT_USER, in_request=True):
            todo = frappe.get_doc({"doctype": "ToDo", "description": "client"}).insert(ignore_permissions=True)
        self.assertFalse(frappe.db.exists(access_log.LOG, {"ref_doctype": "ToDo", "ref_name": todo.name}))

    def test_administrator_in_a_request_is_logged_as_break_glass(self):
        with helpers.use_plan(_plan()), signed_in_as("Administrator", in_request=True):
            todo = frappe.get_doc({"doctype": "ToDo", "description": "break glass"}).insert(ignore_permissions=True)
        level = frappe.db.get_value(access_log.LOG, {"ref_doctype": "ToDo", "ref_name": todo.name}, "level")
        self.assertEqual(level, "Break-glass")

    def test_the_client_cannot_write_the_log(self):
        _ensure_client_admin()
        self.enterContext(helpers.use_plan(_plan()))
        frappe.set_user(CLIENT_USER)
        self.assertFalse(frappe.has_permission(access_log.LOG, "create"))
        frappe.set_user("Administrator")
        row = frappe.get_doc(
            {"doctype": access_log.LOG, "staff_user": "Administrator", "action": "Sign in", "at": frappe.utils.now_datetime()}
        ).insert(ignore_permissions=True)
        frappe.set_user(CLIENT_USER)
        self.assertTrue(frappe.has_permission(access_log.LOG, "read", doc=row))
        self.assertFalse(frappe.has_permission(access_log.LOG, "write", doc=row))
        self.assertFalse(frappe.has_permission(access_log.LOG, "delete", doc=row))


class TestHidingAndGuard(StaffTestCase):
    def test_s8_staff_are_hidden_from_the_client_and_cannot_be_edited(self):
        user = _staff_user()
        _ensure_client_admin()
        with helpers.use_plan(_plan()):
            frappe.set_user(CLIENT_USER)
            self.assertNotIn(user, frappe.get_list("User", pluck="name", limit=0))
            self.assertFalse(frappe.has_permission("User", "write", doc=frappe.get_doc("User", user)))
            # and an ordinary user is not affected
            self.assertTrue(frappe.has_permission("User", "read", doc=frappe.get_doc("User", CLIENT_USER)))

    def test_the_client_cannot_mark_a_user_as_staff(self):
        client = _ensure_client_admin()
        with helpers.use_plan(_plan()):
            doc = frappe.get_doc("User", client)
            doc.set(staff.STAFF_FIELD, SUB)
            with self.assertRaises(frappe.PermissionError):
                doc.save(ignore_permissions=True)

    def test_the_client_cannot_attach_a_staff_members_zitadel_id(self):
        client = _ensure_client_admin()
        with helpers.use_plan(_plan()):
            doc = frappe.get_doc("User", client)
            doc.set_social_login_userid("ticktix", userid=SUB, username=CLIENT_USER)
            with self.assertRaises(frappe.PermissionError):
                doc.save(ignore_permissions=True)

    def test_the_client_cannot_make_itself_company_admin(self):
        client = _ensure_client_admin()
        doc = frappe.get_doc("User", client)
        doc.set(company_admin.COMPANY_ADMIN_FIELD, 1)
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)


class TestAccessRequests(StaffTestCase):
    def _sign_in_with_approval(self):
        plan = _plan(features=("hr.core", "platform.staff_approval"))
        with helpers.use_plan(plan), _signing_in() as calls:
            staff.complete_staff_login(_token(), _state(reason="Ticket 4411"))
            request = frappe.db.get_value(
                staff.ACCESS_REQUEST, {"staff_user": STAFF_EMAIL}, ["name", "status", "reason"], as_dict=True
            )
            subject_set = checks.staff_session_subject()
            awaiting = staff._session_value(staff.AWAITING_KEY)
        return plan, request, calls, subject_set, awaiting

    def test_s9_access_waits_for_the_clients_approval(self):
        plan, request, calls, subject, awaiting = self._sign_in_with_approval()
        self.assertEqual(request.status, "Waiting")
        self.assertEqual(request.reason, "Ticket 4411")
        self.assertEqual(awaiting, request.name)
        self.assertIn("notify_access_request", [c.args[0] for c in calls.posted.call_args_list])

        with helpers.use_plan(plan), signed_in_as(STAFF_EMAIL, staff_subject=SUB, in_request=True):
            frappe.local.session.data[staff.AWAITING_KEY] = request.name
            frappe.local.request.path = "/api/method/frappe.client.get_list"
            with self.assertRaises(frappe.PermissionError):
                staff.check_staff_request()

            frappe.local.request.path = "/api/method/frappe_ticktix.plugins.entitlements.staff.access_status"
            staff.check_staff_request()  # the waiting page may poll

            frappe.db.set_value(staff.ACCESS_REQUEST, request.name, "status", "Approved")
            frappe.local.request.path = "/api/method/frappe.client.get_list"
            staff.check_staff_request()
            self.assertIsNone(staff._session_value(staff.AWAITING_KEY), "approved: no longer held")

    def test_s9_an_unanswered_request_expires_after_60_minutes(self):
        _plan_, request, *_ = self._sign_in_with_approval()
        frappe.db.set_value(
            staff.ACCESS_REQUEST, request.name, "requested_at", frappe.utils.add_to_date(None, minutes=-61)
        )
        with mock.patch.object(frappe.db, "commit"):
            self.assertEqual(staff.expire_access_requests(), 1)
        self.assertEqual(frappe.db.get_value(staff.ACCESS_REQUEST, request.name, "status"), "Expired")

    def test_without_the_option_there_is_no_request(self):
        with helpers.use_plan(_plan()), _signing_in():
            staff.complete_staff_login(_token(), _state())
            self.assertFalse(frappe.db.exists(staff.ACCESS_REQUEST, {"staff_user": STAFF_EMAIL}))


class TestCompanyAdmin(StaffTestCase):
    def test_s10_every_desk_role_except_administrator_and_the_seat_roles(self):
        client = _ensure_client_admin()
        company_admin.make_company_admin(client)
        roles = set(frappe.get_roles(client))
        self.assertIn("System Manager", roles)
        for excluded in ("Administrator", "Agent", "Agent Manager", "CRM Agent"):
            self.assertNotIn(excluded, roles)
        self.assertTrue(set(company_admin.company_admin_roles()) <= roles)
        self.assertTrue(company_admin.is_company_admin(client))

    def test_a_seat_role_added_by_hand_is_kept(self):
        client = _ensure_client_admin()
        company_admin.make_company_admin(client)
        if frappe.db.exists("Role", "Agent"):
            frappe.get_doc("User", client).add_roles("Agent")
            company_admin.sync_company_admins()
            self.assertIn("Agent", frappe.get_roles(client), "never removes a role the client added (D23)")
