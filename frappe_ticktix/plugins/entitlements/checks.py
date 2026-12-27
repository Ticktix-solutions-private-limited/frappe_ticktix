"""
The questions the rest of the code asks: does this client have this feature, what is this
limit, how much have they used, and what state is their subscription in.

This is the whole public surface of entitlements. Nothing outside this package should read
the plan payload directly, and nothing anywhere should ever test a plan name (BR-1.4).

Every answer here is cheap: the plan comes from Redis and the registry indexes are built at
import, so a check is a couple of dict lookups. The budget is 20 ms for the whole request
(§11 performance).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import cache, registry
from frappe_ticktix.plugins.entitlements.plan import Plan, get_plan


class FeatureNotInPlan(frappe.PermissionError):
    """Raised when someone meets a feature their plan does not include.

    It carries the feature key so the message layer can name the feature and the plan that
    has it (message M1 or M2), rather than showing a technical error (BR-5.5).
    """

    def __init__(self, key: str, message: str | None = None):
        self.feature_key = key
        super().__init__(message or _("This feature is not included in your plan."))


class LimitReached(frappe.ValidationError):
    """Raised when a hard limit refuses an action.

    Only ever raised for a limit whose behaviour is ``hard``. A metered limit bills, a soft
    limit warns, and neither raises (BR-6).
    """

    def __init__(self, key: str, limit: Any, used: Any, message: str | None = None):
        self.limit_key = key
        self.limit = limit
        self.used = used
        super().__init__(message or _("You have reached a limit on your plan."))


# --------------------------------------------------------------------------------------
# When enforcement stands down
# --------------------------------------------------------------------------------------

#: A bench-wide switch, read from ``common_site_config.json`` **only**. That file is on the
#: bench's filesystem, which our Press does not expose to a site's owner, so this is ours and
#: not the client's. It is the break-glass for an incident, and what makes local development
#: workable.
#:
#: Never read from site config (code review CS-2, README rule 10). Site config is merged over
#: common config by ``frappe.conf`` and by ``config_manager.get_config_value``, and a key put
#: into one site's config would then switch enforcement off for that site. Clients have no
#: Press login (D62), so they cannot add one today; this is the second safeguard.
BENCH_DISABLE_KEY = "ticktix_entitlements_disabled"

#: Where :func:`complete_staff_login` records the Zitadel subject it has checked (WP1 §7.3
#: step 5). The session lives in Redis and the ``Sessions`` table, which no doctype exposes,
#: so a client cannot write it. This, and nothing read back out of the client's database, is
#: what :func:`is_staff` trusts (WP1 §7.1, code review CS-1).
STAFF_SESSION_KEY = "ticktix_staff_sub"

#: The staff list is trusted for four hours without a fresh plan; the client's own plan keeps
#: its seven days (D27, WP1 §4.4).
STAFF_LIST_MAX_AGE = timedelta(hours=4)

#: The app that makes a site our control plane. It is installed on our ERP and nowhere else
#: (BRD §16), so its presence is how a site knows which of the two it is.
CONTROL_APP = "ticktix_control"


def is_control_plane() -> bool:
    """True when this site is our own ERP rather than a client's site.

    ``ticktix_control`` is installed on our ERP and never on a client site: it holds our
    prices, our discounts and every client's details, so putting it on a client site would
    hand those to that client's System Manager (BRD §16). ``frappe_ticktix.install``
    already complains loudly if it finds both this app and client-site bootstrap keys on one
    site.

    That makes it a reliable answer to "which kind of site am I", and a better one than any
    config flag: there is nothing to set, nothing to forget on a new control plane, and
    nothing a client could switch on. A client would need filesystem access to the bench to
    install an app at all, and with that they could do anything regardless.

    Our ERP has no plan and is never meant to have one, so the gates stand down there.
    """
    cached = cache.get("is_control_plane")
    if cached is not cache.MISSING:
        return cached

    try:
        result = CONTROL_APP in frappe.get_installed_apps()
    except Exception:
        # Before the app list is readable, assume a client site. Failing towards enforcement
        # is the safe direction: the worst case is that our own ERP gates something for a
        # moment during start-up, not that a client gets something free.
        result = False

    return cache.set("is_control_plane", result)


def enforcement_suspended() -> bool:
    """True when the guards must stand down and let the work through.

    Five cases, none of which is a client acting:

    * **this site is our own ERP.** ``frappe_ticktix`` is on every Ticktix site, our ERP
      included, because that is where the feature-key registry and the API contract live
      (§16). But our ERP is not a client: it has no plan and never will, so enforcing
      against the plan it does not have would gate our own staff out of the control plane.
      See :func:`is_control_plane`.
    * **installing, migrating or patching.** These run as Administrator with no request, and
      they legitimately touch doctypes no plan includes. A gate here would brick an upgrade.
    * **the setup wizard**, which builds the site before any plan could apply.
    * **a test run.** A test site has no plan, so everything would be off, and the fixtures
      that every app's tests build would be refused. Our own entitlement tests opt back in
      by setting ``ticktix_enforce_in_test``, which is what their helpers do, so the gates
      are still exercised.
    * **the bench switch above**, ours to set, for an incident or for development.

    It deliberately leaves out two things BR-16 names as channels that must respect the plan:
    data import (``in_import``) and scheduled jobs. Both are gated like any other route.
    """
    if is_control_plane():
        return True

    if frappe.flags.get("in_test") and not frappe.flags.get("ticktix_enforce_in_test"):
        return True

    for flag in ("in_install", "in_install_app", "in_migrate", "in_patch", "in_setup_wizard"):
        if frappe.flags.get(flag):
            return True

    cached = cache.get("enforcement_off")
    if cached is not cache.MISSING:
        return cached

    try:
        # common_site_config.json only: never frappe.conf or get_config_value, which let a
        # site's own config override it (CS-2).
        result = bool(frappe.get_common_site_config().get(BENCH_DISABLE_KEY))
    except Exception:
        result = False

    return cache.set("enforcement_off", result)


# --------------------------------------------------------------------------------------
# Ticktix staff
# --------------------------------------------------------------------------------------


def is_staff(user: str | None = None) -> bool:
    """True when this user passes the plan's gates as verified Ticktix staff.

    **Administrator is never staff** (product-owner answer PO-4, 13 Dec 2026). It is gated by
    the plan like a client user, whether signed in at the desk, in a scheduled or background
    job, or in a console. Administrator still stays with Ticktix (D21, D62), but the only way
    past the plan is a staff member's own Zitadel sign-in, and the emergency route is the
    bench switch in ``common_site_config.json`` (:func:`enforcement_suspended`). Install,
    migrate and patch stand down separately, through :func:`enforcement_suspended`.

    **Staff** must hold all of these at once (D27, WP1 §7.1):

    1. the request is the staff member's own session. ``is_staff`` for any *other* user is
       False; meters and user lists use :func:`staff_user_ids` instead;
    2. the session carries the Zitadel subject :func:`complete_staff_login` checked against
       the token (:data:`STAFF_SESSION_KEY`);
    3. that subject is on this site's staff list as ``zitadel:<sub>``. **Never an email**
       (D27, code review CS-4);
    4. the staff list is under four hours old (D27).

    Never by a field, a role or a child row on the client's own database. Frappe does not
    enforce ``read_only`` on the server, so a client System Manager could copy a real staff
    member's subject onto their own user (code review CS-1, README rule 10).

    Staff bypass customisation limits, are never counted on any meter, and everything done
    under bypass is logged (BR-12).
    """
    session_user = frappe.session.user
    user = user or session_user

    if user in ("Guest", "", "Administrator") or user != session_user:
        return False

    cache_key = f"is_staff:{user}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached

    return cache.set(cache_key, _resolve_staff())


def staff_session_subject() -> str | None:
    """The Zitadel subject this session's staff sign-in verified, or None.

    Written only by the staff sign-in after its three token checks (WP1 §7.3), never by
    anything a client can reach.
    """
    try:
        session_data = getattr(frappe.local.session, "data", None) or {}
        return session_data.get(STAFF_SESSION_KEY) or None
    except Exception:
        return None


def staff_user_ids() -> set[str]:
    """The local users who are Ticktix staff on this site, for **counting and hiding only**.

    Meters leave these users out, and user lists hide them (WP1 §7.1, README rule 7). This
    never grants access: :func:`is_staff` does that, for the session's own user only.

    A user counts when their Zitadel subject (from ``User Social Login``, provider
    ``ticktix``) is on this site's staff list (a row with that ``zitadel_id``, not past its
    ``valid_until``), **and** that subject is
    held by exactly one local user. A subject copied onto a second user makes neither of
    them staff, so a client cannot hide a paying user from the meters by copying a staff
    member's ID onto them. Never by email (D27).
    """
    subjects = set(get_plan().staff_ids)
    if not subjects:
        return set()

    holders: dict[str, set[str]] = {}
    for row in frappe.get_all(
        "User Social Login",
        filters={"parenttype": "User", "provider": "ticktix", "userid": ("in", list(subjects))},
        fields=["parent", "userid"],
    ):
        holders.setdefault(row.userid, set()).add(row.parent)

    return {next(iter(users)) for users in holders.values() if len(users) == 1}


def _resolve_staff() -> bool:
    subject = staff_session_subject()
    if not subject:
        return False

    plan = get_plan()
    # On the list, by Zitadel ID, and the row has not passed its valid_until (D27).
    if subject not in plan.staff_ids:
        return False

    # A staff list we have not heard about for four hours is not trusted (D27). Client users
    # are not affected; only the bypass stops.
    age = plan.age
    return age is not None and age < STAFF_LIST_MAX_AGE


# --------------------------------------------------------------------------------------
# Features
# --------------------------------------------------------------------------------------


def has_feature(key: str, *, plan: Plan | None = None, user: str | None = None) -> bool:
    """True when this client's plan includes the feature named by ``key``.

    The order of reasoning:

    1. Single sign-on, the mobile app, data export, storage and basic branding are on for
       everyone, in every state, including a lapsed account (BRL-9).
    2. A key marked staff-only is for Ticktix staff and never for a client user.
    3. A site that has never been given a plan has nothing on (banner B8).
    4. A suspended or closed account has only the always-on features.
    5. Server-side code needs dedicated hosting, whatever the contract says (D15).
    6. A key whose app is not installed has nothing to switch on.
    7. A live override wins over the plan, in either direction (BR-2.4).
    8. Otherwise the key must be in the plan, and so must the key it depends on.

    A key that is not in the plan is off. That is how a feature we have chosen not to sell,
    and anything new that an upstream upgrade brings, stay unavailable until someone places
    them (BRL-14).
    """
    feature = registry.FEATURES_BY_KEY.get(key)
    plan = plan or get_plan()

    # 1. never restricted, on any plan or in any state
    if key in registry.ALWAYS_ON:
        return True

    # 2. ours, not the client's
    if key in registry.STAFF_ONLY:
        return is_staff(user)

    if is_staff(user):
        # Staff see everything while implementing, and every change they make is logged.
        # Server-side code still needs dedicated hosting, which rule 5 below enforces.
        if key not in registry.DEDICATED_ONLY:
            return True

    # 3. no plan has ever arrived
    if not plan.provisioned:
        return False

    # 4. suspended or closed: only the always-on features remain
    if plan.state in ("suspended", "closed"):
        return False

    # 5. server-side code runs only on a dedicated bench, because the switch that allows it
    #    is bench-wide and would open every site on a shared server (D15)
    if key in registry.DEDICATED_ONLY and plan.hosting != "dedicated":
        return False

    # 6. nothing to gate if the app is not here
    if feature and feature.requires_app and not _app_installed(feature.requires_app):
        return False

    # 7. an override for this client, with a reason and an owner, recorded on our ERP
    override = plan.override_for(key)
    if override is not None:
        if not bool(override.get("value")):
            return False
        return _dependency_met(feature, plan, user)

    # 8. the plan itself
    if key not in plan.features:
        return False

    return _dependency_met(feature, plan, user)


def _dependency_met(
    feature: registry.Feature | None, plan: Plan, user: str | None
) -> bool:
    """A key that names another key is only on when that one is too.

    Statutory payroll needs payroll, the master production schedule needs manufacturing, and
    timesheets need ERP projects.
    """
    if not feature or not feature.requires_feature:
        return True
    return has_feature(feature.requires_feature, plan=plan, user=user)


def _app_installed(app: str) -> bool:
    cache_key = f"app_installed:{app}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached
    try:
        result = app in frappe.get_installed_apps()
    except Exception:
        result = False
    return cache.set(cache_key, result)


def require_feature(key: str, *, user: str | None = None) -> None:
    """Refuse unless the plan includes ``key`` (see :func:`refuse_feature`).

    The caller's job is to call this before doing the work. A user meets message M1 or M2,
    which names the feature, the plan that has it and who to contact, so they never meet a
    technical error (BR-5.5).
    """
    if not has_feature(key, user=user):
        refuse_feature(key)


def refuse_feature(keys: str | tuple[str, ...] | list[str], *, doctype: str | None = None) -> None:
    """Raise the refusal for a feature that is off. Always raises.

    ``keys`` is one key or every key that covers the thing refused, first key first.

    * If any of them is a D9-closed key (:data:`registry.CLOSED_D9`: ERPNext's own CRM,
      ticketing and call logging), it is answered as if the screen did not exist: Frappe's
      normal "not found", HTTP 404, with no plan message (D63, WP2 §3.5, which replaces the
      old message M8).
    * Anything else raises :class:`FeatureNotInPlan` with message M1 or M2 (BR-5.5).
    """
    keys = (keys,) if isinstance(keys, str) else tuple(keys)
    if any(key in registry.CLOSED_D9 for key in keys):
        raise frappe.DoesNotExistError(
            _("{0} not found").format(_(doctype)) if doctype else _("Not found")
        )

    from frappe_ticktix.plugins.entitlements import messages

    text = messages.feature_refused(keys[0])
    # Also into the message log, so the desk shows M1 / M2: its 403 handler reads
    # ``_server_messages`` and otherwise shows Frappe's own "You do not have enough
    # permissions" (found by the browser check, 14 Dec 2026).
    frappe.msgprint(text, title=messages.title("M1"), indicator="orange")
    raise FeatureNotInPlan(keys[0], text)


def has_product(code: str, *, plan: Plan | None = None) -> bool:
    """True when the client has bought this product at all.

    A product they have not bought is completely unavailable: no menu, no screen, no mobile
    tab, no API, no report (BR-2.2). A free plan of a product still counts as having it.
    """
    plan = plan or get_plan()
    if is_staff():
        return True
    if not plan.provisioned:
        return False
    if plan.state in ("suspended", "closed"):
        return False
    return code in plan.products


def product_plan(code: str, *, plan: Plan | None = None) -> dict[str, Any]:
    """The client's plan for one product: its name, meter, included units and caps."""
    plan = plan or get_plan()
    return (plan.products or {}).get(code) or {}


# --------------------------------------------------------------------------------------
# Limits
# --------------------------------------------------------------------------------------


def get_limit(
    key: str, *, plan: Plan | None = None, company: str | None = None
) -> dict[str, Any] | None:
    """Return a limit as ``{"key", "value", "behaviour", "warn_at"}``, or ``None`` for no limit.

    ``None`` means unlimited, not zero. A limit the plan does not mention is not a limit, so
    it never blocks anything. With ``company``, that company's own row applies if the plan has
    one, else the site-wide row (D34). ``warn_at`` is a fraction, from the plan's
    ``warn_at_pct`` (WP1 §4.1).
    """
    plan = plan or get_plan()

    override = plan.override_for(key)
    raw = plan.limit_row(key, company)

    if override is None and raw is None:
        return None

    definition = registry.LIMITS_BY_KEY.get(key)
    value = override.get("value") if override is not None else (raw or {}).get("value")
    behaviour = (raw or {}).get("behaviour") or (
        definition.default_behaviour if definition else "hard"
    )
    warn_at = _warn_at(raw)

    if behaviour == "unlimited" or value in (None, ""):
        return None

    return {"key": key, "value": value, "behaviour": behaviour, "warn_at": warn_at}


def _warn_at(row: dict[str, Any] | None) -> float:
    """The warning threshold as a fraction. The contract carries ``warn_at_pct`` (80); a plan
    cached from an older ERP carried ``warn_at`` as a fraction (0.8)."""
    row = row or {}
    if row.get("warn_at_pct"):
        return float(row["warn_at_pct"]) / 100
    return float(row.get("warn_at") or 0.8)


def plan_value(key: str, *, plan: Plan | None = None, default: Any = None) -> Any:
    """The raw value the plan carries for a key, whatever its behaviour.

    Not the same question as :func:`get_limit`. A limit asks "is there a ceiling, and what
    happens at it", and answers ``None`` for unlimited, because an unlimited ceiling cannot
    be exceeded.

    Some values in the plan are not ceilings at all: how often the mobile app reports a
    location, and how long raw location points are kept (D6). The plan owns those outright —
    "the plan, not the client, sets the location frequency" — and they are enforced by being
    applied, not by refusing anything. Asking :func:`get_limit` for one of those returns
    ``None`` as soon as its behaviour is ``unlimited``, which would quietly drop the plan's
    value and leave the client's own setting in place. So they are read through here.

    An override still wins, so ops can give one client a different interval without a plan.
    """
    plan = plan or get_plan()

    override = plan.override_for(key)
    if override is not None and override.get("value") not in (None, ""):
        return override["value"]

    raw = plan.limit_row(key)
    if not raw or raw.get("value") in (None, ""):
        return default

    return raw["value"]


def current_usage(key: str, *, company: str | None = None) -> float:
    """How much of a meter this client is using right now.

    A live count, not yesterday's snapshot: a hard cap has to refuse the eleventh employee as
    it is added, so it cannot work off a daily reading (BR-4.1). Counted once per request.

    Ticktix staff are excluded from every seat meter (BR-12.2), which the counters handle.
    """
    cache_key = f"usage:{key}:{company or ''}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached

    from frappe_ticktix.plugins.entitlements.meters import counters

    try:
        value = counters.count(key, company=company)
    except Exception:
        # A counter that fails must not block the client's work. Report it and treat the
        # meter as unknown, which means no hard cap fires on a number we cannot trust.
        frappe.log_error(frappe.get_traceback(), f"Entitlements: meter {key} failed")
        value = 0.0

    return cache.set(cache_key, value)


def check_limit(
    key: str, *, increment: float = 1, company: str | None = None, units: str | None = None
) -> dict[str, Any]:
    """Decide what happens when an action would take a meter to or past its limit.

    Returns ``{"allowed", "behaviour", "limit", "used", "would_be", "warn"}``. It does not
    raise: the caller decides, because the same limit blocks a create and only warns on a
    report. :func:`enforce_limit` is the raising form.

    The behaviour comes from the plan, never from code, so the BR-6 table is a default held
    in ``ticktix_control`` (BR-6).
    """
    limit = get_limit(key, company=company)
    used = current_usage(key, company=company)
    would_be = used + increment

    if limit is None:
        return {
            "allowed": True,
            "behaviour": "unlimited",
            "limit": None,
            "used": used,
            "would_be": would_be,
            "warn": False,
        }

    behaviour = limit["behaviour"]
    value = limit["value"]
    warn_at = limit.get("warn_at") or 0.8

    return {
        "allowed": behaviour != "hard" or would_be <= value,
        "behaviour": behaviour,
        "limit": value,
        "used": used,
        "would_be": would_be,
        "warn": bool(value) and would_be >= value * warn_at,
        "units": units,
    }


def enforce_limit(
    key: str, *, increment: float = 1, company: str | None = None, units: str | None = None
) -> dict[str, Any]:
    """Refuse the action if a hard limit would be exceeded, and return the verdict either way.

    Raises :class:`LimitReached` only for a hard limit. A metered limit allows the action and
    bills it, and a soft limit allows it and warns, because a paying client is never blocked
    for growing (BRL-5).
    """
    verdict = check_limit(key, increment=increment, company=company, units=units)
    if not verdict["allowed"]:
        raise LimitReached(key, verdict["limit"], verdict["used"])
    return verdict


# --------------------------------------------------------------------------------------
# Subscription state
# --------------------------------------------------------------------------------------


def subscription_state(*, plan: Plan | None = None) -> str:
    """The subscription's state: active, grace, read_only, suspended or closed (BR-8)."""
    return (plan or get_plan()).state


def is_read_only(*, plan: Plan | None = None) -> bool:
    """True when the account may be viewed and exported but not changed (BR-8, D14).

    Writes are refused by the write guard, with two deliberate exceptions it handles:
    payroll for a pay period ending before or during read-only, and the actions listed as
    never blocked.
    """
    return subscription_state(plan=plan) == "read_only"


def is_suspended(*, plan: Plan | None = None) -> bool:
    """True when users can no longer sign in, and only export remains (BR-8, D14)."""
    return subscription_state(plan=plan) in ("suspended", "closed")


def is_in_grace(*, plan: Plan | None = None) -> bool:
    """True during the fifteen days after an invoice's due date. Full access, with a banner."""
    return subscription_state(plan=plan) == "grace"


def trials(*, plan: Plan | None = None, status: str | None = None) -> list[dict[str, Any]]:
    """The trials the plan delivered, one per product (D32), optionally by status.

    Our ERP applies a trial before sending the plan, so the site simply sees the trial plan's
    features. This list drives banners B6, B7 and B9 (TN §2.1).
    """
    rows = (plan or get_plan()).trials
    return [row for row in rows if status is None or row.get("status") == status]


def trial(*, plan: Plan | None = None, product: str | None = None) -> dict[str, Any] | None:
    """The live trial, for one product or the first of them, or None."""
    for row in trials(plan=plan, status="active"):
        if product is None or row.get("product") == product:
            return row
    return None
