"""
Ticktix staff on a client site (WP1 §7, D20, D21, D27).

A staff member signs in with their own Zitadel account in the Ticktix organisation, through
"Open as staff" in our ERP's My client sites page, which links to :func:`staff_login`. Three
checks on the token (:func:`complete_staff_login`), then the verified Zitadel subject is
written into the session. :func:`checks.is_staff` trusts that session value and nothing else:
never a role, an email, or a field on the client's own database (SP-1, CS-1).

Administrator is not staff (PO-4, 13 Dec 2026): it is gated by the plan like a client user.

Also here:

* :func:`check_staff_request`: every request by a staff session re-checks the list, and ends
  the session when the person is no longer on it (§7.6);
* :func:`enforce_staff`: after every fetch and hourly, staff no longer on the list are
  disabled (never deleted) and signed out (§7.7);
* staff are hidden from the client's user list and cannot be edited by the client (§7.8);
* the staff identity on a user cannot be set or copied by anyone but this module (§7.1);
* access requests for the Enterprise option ``platform.staff_approval`` (§6.2, §7.3 step 7).

**Which local user a staff member is.** The hidden field ``ticktix_staff_zitadel_id`` on
User finds it, hides it and lets :func:`enforce_staff` disable it. It never grants anything.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import checks, client, messages
from frappe_ticktix.plugins.entitlements.plan import Plan, get_plan

#: the Custom Field on User that names a staff member's Zitadel subject (hidden, never trusted)
STAFF_FIELD = "ticktix_staff_zitadel_id"

#: the claim Zitadel puts in the token for the organisation the user belongs to
ORG_CLAIM = "urn:zitadel:iam:user:resourceowner:id"

#: session data: the Access Request this session is waiting on (``platform.staff_approval``)
AWAITING_KEY = "ticktix_access_request"

#: how long a staff member waits for the client's answer before the request expires (WP1 §6.2)
APPROVAL_TIMEOUT = timedelta(minutes=60)

ACCESS_REQUEST = "Ticktix Access Request"

#: what a staff session may still reach while it waits for the client's approval. WP6 builds
#: the waiting page itself.
ALLOWED_WHILE_WAITING = (
    "/api/method/frappe_ticktix.plugins.entitlements.staff.access_status",
    "/api/method/logout",
    "/api/method/frappe.auth.get_logged_user",
    "/assets/",
    # the waiting page and its poll (WP6 §8.3)
    "/ticktix-staff-waiting",
    "/api/method/frappe_ticktix.plugins.lifecycle.approval.poll_access_request",
)

#: levels whose staff get every role except Administrator (D21). Support gets System
#: Manager plus the roles of the products bought; an unknown or missing level is Support.
FULL_ACCESS_LEVELS = {"implementation", "platform"}


class StaffRefused(Exception):
    """A staff sign-in that fails one of the checks. ``code`` goes to our ERP for alert A8."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


# --------------------------------------------------------------------------------------
# Signing in (§7.2, §7.3)
# --------------------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True)
def staff_login(redirect_to: str | None = None):
    """Send a Ticktix staff member to Zitadel's sign-in, for the Ticktix organisation.

    No button or link on the client's site points here: ops reach it from our ERP. The link
    is built exactly as the client's own sign-in (``api.v1.ticktix_login``), with the Ticktix
    organisation in the scope and ``staff`` in the state.
    """
    from frappe_ticktix.api.v1 import ticktix_authorize_url
    from frappe_ticktix.config.config_manager import build_org_scope

    try:
        plan = get_plan()
        _check_list(plan)
    except StaffRefused as refused:
        return _refuse_page(refused)

    url = ticktix_authorize_url(
        scope=build_org_scope(plan.staff_org_id), redirect_to=redirect_to, extra_state={"staff": 1}
    )
    frappe.local.response["type"] = "redirect"
    frappe.local.response["location"] = url
    return ""


def complete_staff_login(user_info: dict[str, Any], state: str | None, id_token: str | None = None):
    """Finish a staff sign-in after Zitadel has sent the person back (§7.3).

    Called from ``login_callback.handle_ticktix_oauth`` when the state carries ``staff``.
    The state is not trusted for anything but the redirect: a forged ``staff`` flag only
    brings a token here to fail the checks, and a staff token without it meets the
    organisation check on the normal path (§7.5).
    """
    subject = (user_info.get("sub") or "").strip()
    plan = get_plan()

    try:
        row = _check_token(user_info, plan)
        user = _local_user(subject, _email_for(row, user_info))
    except StaffRefused as refused:
        _report_refusal(subject, refused.code)
        return _refuse_page(refused)

    user = _provision(user, subject, row, user_info, plan)

    frappe.local.login_manager.login_as(user)
    _set_session_value(checks.STAFF_SESSION_KEY, subject)

    from frappe_ticktix.plugins.entitlements import access_log

    access_log.log(user, "Sign in", row=row)

    if _approval_required(plan):
        _open_access_request(user, row, state)

    frappe.db.commit()

    from frappe_ticktix.plugins.authentication.login_callback import cache_id_token
    from frappe.utils.oauth import redirect_post_login

    cache_id_token(id_token)
    redirect_post_login(desk_user=True, redirect_to=_redirect_from(state), provider="ticktix")


def _check_list(plan: Plan) -> None:
    """The parts of the check that do not need a token: is there a list we can trust?"""
    if checks.is_control_plane():
        raise StaffRefused("control_plane", _("this is our own ERP, not a client site"))
    if not plan.provisioned:
        raise StaffRefused("no_plan", _("this site has no plan yet"))
    if not plan.staff_org_id:
        raise StaffRefused("no_staff_org", _("the Ticktix organisation is not set for this site"))
    age = plan.age
    if age is None or age >= checks.STAFF_LIST_MAX_AGE:
        raise StaffRefused("list_stale", _("the staff list is out of date"))


def _check_token(user_info: dict[str, Any], plan: Plan) -> dict[str, Any]:
    """The three checks of §7.3. Returns the person's staff row."""
    _check_list(plan)

    # Check 1: the account belongs to the Ticktix organisation, not the client's.
    if str(user_info.get(ORG_CLAIM) or "") != str(plan.staff_org_id):
        raise StaffRefused("wrong_org", _("your account is not in the Ticktix organisation"))

    subject = (user_info.get("sub") or "").strip()
    row = next((r for r in plan.staff_rows if r.get("zitadel_id") == subject), None) if subject else None

    # Check 2: on this site's list, by Zitadel ID. Never by email (D27).
    if row is None:
        raise StaffRefused("not_on_list", _("you are not on this site's staff list"))

    # Check 3: the row's dates.
    if subject not in plan.staff_ids:
        raise StaffRefused("expired", _("your access to this site has ended"))

    return row


def _email_for(row: dict[str, Any], user_info: dict[str, Any]) -> str:
    """The staff member's address: from our ERP's row, else from the verified token.

    The token's address is a Ticktix one, because check 1 has passed.
    """
    return (row.get("email") or user_info.get("email") or "").strip().lower()


def _local_user(subject: str, email: str) -> str | None:
    """The local user this staff member signs in as, or None to create one.

    Never takes over a client's own user. A user found by email that is not already this
    staff member's is refused, so a client who created ``someone@ticktix.com`` beforehand
    cannot have a staff member signed into an account the client controls.
    """
    holders = frappe.get_all("User", filters={STAFF_FIELD: subject}, pluck="name")
    if len(holders) == 1:
        return holders[0]
    if len(holders) > 1:
        raise StaffRefused("conflict", _("more than one user on this site has your Ticktix ID"))

    if not email:
        raise StaffRefused("no_email", _("your account has no email address"))

    if frappe.db.exists("User", email):
        raise StaffRefused("conflict", _("a client user already has your email address"))

    return None


def _provision(user: str | None, subject: str, row: dict[str, Any], user_info: dict[str, Any], plan: Plan) -> str:
    """Create or update the staff member's local user and give it the roles of the level.

    ``ticktix_staff_provisioning`` lets this past :func:`guard_staff_fields`, and stops the
    Zitadel provisioner pushing a Ticktix person into the client's organisation.
    """
    email = _email_for(row, user_info)
    roles = roles_for_level(row.get("level"), plan)

    frappe.flags.ticktix_staff_provisioning = True
    try:
        if user:
            doc = frappe.get_doc("User", user)
        else:
            doc = frappe.new_doc("User")
            doc.email = email
            doc.first_name = user_info.get("given_name") or user_info.get("name") or email.split("@")[0]
            doc.last_name = user_info.get("family_name") or ""
            doc.send_welcome_email = 0

        doc.user_type = "System User"
        doc.enabled = 1  # back on the list: enabled again at sign-in, not before (§7.7)
        doc.set(STAFF_FIELD, subject)
        doc.social_logins = [s for s in doc.get("social_logins") or [] if s.provider != "ticktix"]
        doc.set_social_login_userid("ticktix", userid=subject, username=email)
        # Exactly the roles of the level, every sign-in (D21).
        doc.set("roles", [])
        for role in roles:
            doc.append("roles", {"role": role})
        doc.flags.ignore_permissions = True
        doc.save(ignore_permissions=True) if not doc.is_new() else doc.insert(ignore_permissions=True)
        return doc.name
    finally:
        frappe.flags.ticktix_staff_provisioning = False


def roles_for_level(level: str | None, plan: Plan) -> list[str]:
    """The roles a staff level gets (D21).

    Support: System Manager and the roles of the products bought. Implementation and
    Platform: every role except Administrator. A missing or unknown level is Support, the
    smallest, until our ERP sends levels (WP4 B-9).
    """
    from frappe_ticktix.plugins.entitlements import company_admin

    if str(level or "").lower() in FULL_ACCESS_LEVELS:
        return company_admin.all_desk_roles()
    return sorted({"System Manager", *company_admin.product_roles(plan)})


def _refuse_page(refused: StaffRefused):
    frappe.respond_as_web_page(
        _("Staff sign-in refused"),
        messages.render("S1", reason=refused.reason),
        success=False,
        http_status_code=403,
    )


def _report_refusal(subject: str, code: str) -> None:
    """Tell our ERP, so three refusals in an hour raise alert A8 (WP4 §9.8). Never blocks."""
    try:
        client.enqueue_post(
            "report_event",
            {
                "type": "staff_signin_refused",
                "at": datetime.now(timezone.utc).isoformat(),
                "zitadel_id": subject or None,
                "reason": code,
            },
        )
    except Exception:
        frappe.logger("entitlements").warning("Could not queue the staff refusal report")


def _set_session_value(key: str, value: Any) -> None:
    """Write into the signed-in session's own data, which no doctype exposes (SP-1)."""
    session_obj = getattr(frappe.local, "session_obj", None)
    data = session_obj.data.data if session_obj is not None else frappe.local.session.data
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    if frappe.local.session.data is not data:
        if value is None:
            frappe.local.session.data.pop(key, None)
        else:
            frappe.local.session.data[key] = value
    if session_obj is not None:
        session_obj.update(force=True)


def _session_value(key: str) -> Any:
    try:
        return (getattr(frappe.local.session, "data", None) or {}).get(key)
    except Exception:
        return None


def _redirect_from(state: str | None) -> str | None:
    try:
        return json.loads(base64.b64decode(state or "").decode("utf-8")).get("redirect_to")
    except Exception:
        return None


# --------------------------------------------------------------------------------------
# Every staff request (§7.6)
# --------------------------------------------------------------------------------------


def check_staff_request() -> None:
    """End a staff session whose person is no longer staff; hold one awaiting approval.

    In ``before_request`` and ``auth_hooks``: ``before_request`` runs before Frappe signs in
    an API key or token caller, ``auth_hooks`` after (WP1 §7.6, WP2). One cached lookup.
    """
    subject = checks.staff_session_subject()
    if not subject:
        return

    user = frappe.session.user
    if not user or user == "Guest":
        return

    if not checks.is_staff():
        end_staff_session(user, reason="no longer on the list")
        frappe.throw(
            messages.render("S1", reason=_("your access to this site has ended")),
            frappe.AuthenticationError,
        )

    request_name = _session_value(AWAITING_KEY)
    if request_name:
        _hold_until_approved(user, request_name)


def end_staff_session(user: str, *, reason: str = "") -> None:
    """Disable the user (never delete) and end every session it has (§7.6, §7.7)."""
    from frappe.sessions import clear_sessions

    from frappe_ticktix.plugins.entitlements import access_log

    if frappe.db.get_value("User", user, "enabled"):
        frappe.db.set_value("User", user, "enabled", 0, update_modified=False)
    clear_sessions(user=user, force=True)
    access_log.log(user, "Sign out", note=reason)
    frappe.db.commit()


# --------------------------------------------------------------------------------------
# When the staff list changes (§7.7)
# --------------------------------------------------------------------------------------


def enforce_staff(plan: Plan | None = None) -> int:
    """Disable and sign out every staff user no longer on the list, or past their dates.

    Runs after every successful fetch and hourly. Never deletes a user. Someone put back on
    the list is enabled again at their next staff sign-in, not here. Returns how many users
    were signed out.
    """
    if checks.is_control_plane() or not frappe.get_meta("User").has_field(STAFF_FIELD):
        return 0

    plan = plan or get_plan(allow_fetch=False)
    current = plan.staff_ids
    ended = 0
    for row in frappe.get_all(
        "User",
        filters={STAFF_FIELD: ("is", "set"), "enabled": 1},
        fields=["name", STAFF_FIELD],
    ):
        if row.get(STAFF_FIELD) in current:
            continue
        end_staff_session(row.name, reason="removed from the staff list or past its dates")
        ended += 1
    return ended


def staff_expiry_job() -> None:
    enforce_staff()


# --------------------------------------------------------------------------------------
# The staff identity cannot be set by the client (§7.1)
# --------------------------------------------------------------------------------------


def guard_staff_fields(doc, method=None) -> None:
    """Refuse any change that makes a user look like Ticktix staff (``User`` validate).

    Two ways a client could try: the hidden staff field, or a ``ticktix`` sign-in link carrying
    a staff member's Zitadel ID. Either would have a staff member signed into an account the
    client controls, or hide a paying user from the lists. Only :func:`_provision` may, and
    Data Import, the REST API and the desk all pass through ``validate``.
    """
    if frappe.flags.get("ticktix_staff_provisioning") or frappe.flags.get("in_install"):
        return

    before = None if doc.is_new() else doc.get_doc_before_save()

    def old(fieldname):
        return before.get(fieldname) if before is not None else None

    from frappe_ticktix.plugins.entitlements.company_admin import COMPANY_ADMIN_FIELD

    for fieldname in (STAFF_FIELD, COMPANY_ADMIN_FIELD):
        if (doc.get(fieldname) or None) != (old(fieldname) or None):
            _refuse_identity_change(doc)

    staff_subjects = _known_staff_subjects()
    if not staff_subjects:
        return

    had = {s.userid for s in (before.get("social_logins") if before is not None else []) or [] if s.provider == "ticktix"}
    for link in doc.get("social_logins") or []:
        if link.provider == "ticktix" and link.userid in staff_subjects and link.userid not in had:
            _refuse_identity_change(doc)


def _known_staff_subjects() -> set[str]:
    subjects = {r.get("zitadel_id") for r in get_plan(allow_fetch=False).staff_rows if r.get("zitadel_id")}
    if frappe.get_meta("User").has_field(STAFF_FIELD):
        subjects |= set(frappe.get_all("User", filters={STAFF_FIELD: ("is", "set")}, pluck=STAFF_FIELD))
    return subjects


def _refuse_identity_change(doc) -> None:
    from frappe_ticktix.plugins.entitlements import audit

    audit.record_refusal(audit.REFUSAL_FEATURE, "platform.sso", doctype="User")
    frappe.throw(_("Only Ticktix can link a user to Ticktix staff."), frappe.PermissionError)


# --------------------------------------------------------------------------------------
# Staff are hidden from the client (§7.8, D20)
# --------------------------------------------------------------------------------------


def user_query_conditions(user: str | None = None) -> str:
    """Leave staff users out of the client's user lists and pickers."""
    if checks.is_control_plane() or checks.is_staff():
        return ""
    if not frappe.get_meta("User").has_field(STAFF_FIELD):
        return ""
    return f"ifnull(`tabUser`.`{STAFF_FIELD}`, '') = ''"


def user_has_permission(doc, ptype=None, user=None, debug=False):
    """A client cannot open, change or delete a staff user's record.

    Frappe reads any falsy answer, None included, as a refusal: True means "no objection".
    """
    if not doc.get(STAFF_FIELD):
        return True
    if checks.is_control_plane() or checks.is_staff():
        return True
    return False


# --------------------------------------------------------------------------------------
# Access requests: the client approves staff access first (§6.2, platform.staff_approval)
# --------------------------------------------------------------------------------------


def _approval_required(plan: Plan) -> bool:
    """Read from the plan itself: ``has_feature`` answers yes to everything for staff."""
    return "platform.staff_approval" in plan.features


def _open_access_request(user: str, row: dict[str, Any], state: str | None) -> str:
    reason = ""
    try:
        reason = (json.loads(base64.b64decode(state or "").decode("utf-8")).get("reason") or "")[:500]
    except Exception:
        pass

    request = frappe.get_doc(
        {
            "doctype": ACCESS_REQUEST,
            "staff_user": user,
            "staff_name": frappe.utils.get_fullname(user),
            "level": _level_label(row.get("level")),
            "via": row.get("via") or "",
            "reason": reason,
            "requested_at": frappe.utils.now_datetime(),
            "status": "Waiting",
            "session_sid_hash": hashlib.sha256((frappe.session.sid or "").encode()).hexdigest(),
        }
    ).insert(ignore_permissions=True)

    _set_session_value(AWAITING_KEY, request.name)

    from frappe_ticktix.plugins.entitlements import access_log

    access_log.log(user, "Access requested", row=row)
    client.enqueue_post(
        "notify_access_request",
        {
            "request": request.name,
            "staff_name": request.staff_name,
            "level": request.level,
            "via": request.via,
            "reason": reason,
            "requested_at": str(request.requested_at),
        },
    )
    return request.name


def _hold_until_approved(user: str, request_name: str) -> None:
    status = frappe.db.get_value(ACCESS_REQUEST, request_name, "status")
    if status == "Approved":
        _set_session_value(AWAITING_KEY, None)
        return
    if status in ("Refused", "Expired", None):
        _set_session_value(AWAITING_KEY, None)
        end_staff_session(user, reason=f"access request {status or 'missing'}")
        frappe.throw(messages.render("S2"), frappe.AuthenticationError)

    path = getattr(getattr(frappe.local, "request", None), "path", "") or ""
    if any(path.startswith(allowed) for allowed in ALLOWED_WHILE_WAITING):
        return
    frappe.throw(_("Waiting for the client to approve your access."), frappe.PermissionError)


@frappe.whitelist()
def access_status() -> dict[str, Any]:
    """What the waiting page polls (WP6 builds the page)."""
    request_name = _session_value(AWAITING_KEY)
    if not request_name:
        return {"status": "Approved" if checks.is_staff() else None}
    return {"status": frappe.db.get_value(ACCESS_REQUEST, request_name, "status")}


def expire_access_requests() -> int:
    """Waiting longer than 60 minutes becomes Expired (every 5 minutes)."""
    if not frappe.db.exists("DocType", ACCESS_REQUEST):
        return 0
    cutoff = frappe.utils.now_datetime() - APPROVAL_TIMEOUT
    names = frappe.get_all(
        ACCESS_REQUEST, filters={"status": "Waiting", "requested_at": ("<", cutoff)}, pluck="name"
    )
    for name in names:
        frappe.db.set_value(
            ACCESS_REQUEST, name, {"status": "Expired", "answered_at": frappe.utils.now_datetime()}
        )
    if names:
        frappe.db.commit()
    return len(names)


def _level_label(level: str | None) -> str:
    return {"support": "Support", "implementation": "Implementation", "platform": "Platform"}.get(
        str(level or "").lower(), "Support"
    )
