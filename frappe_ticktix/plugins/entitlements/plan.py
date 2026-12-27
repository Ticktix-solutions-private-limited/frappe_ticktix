"""
Fetching the plan from our ERP, and caching it where the client cannot reach it.

The plan is never in the client's database and never in their site config: a client's System
Manager must not be able to change what they have bought (BR-15.1). So it is cached in two
places, neither of which a client user can read or write:

1. **Redis**, the hot path, so a feature check costs no I/O.
2. **a file** at ``sites/<site>/ticktix/entitlements.json``, outside ``public/`` and
   ``private/``, so no ``File`` record and no download route can reach it. It survives a Redis
   flush and a bench restart, and it is what carries the plan through the seven-day window
   when our ERP cannot be reached.

If the plan cannot be read at all, the last known plan stays in force and we are alerted. It
never falls back to "everything on" or to "everything off" (BR-15.3).

Technical notes §2.1.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import frappe

from frappe_ticktix.config.config_manager import get_control_config
from frappe_ticktix.plugins.entitlements import contract

#: How long a fetched plan is treated as fresh before the site asks again. The five-minute
#: fetch is only the safety net: ops changes arrive within seconds through "refresh now".
FETCH_TTL = timedelta(minutes=5)

#: How long a cached plan keeps being applied once our ERP has stopped answering. Past this,
#: it is STILL applied, and still alerted on: losing contact with us must never interrupt a
#: client's work (BR-15.3).
STALE_AFTER = timedelta(days=7)

#: How long the request-level copy of the plan lives in Redis.
REDIS_KEY = "ticktix:entitlements:plan"
REDIS_TTL = 600  # seconds; longer than FETCH_TTL so a slow fetch never empties the hot path

#: Set while a fetch is in flight, so a burst of requests triggers one fetch, not hundreds.
REDIS_FETCH_LOCK = "ticktix:entitlements:fetching"

CACHE_DIRNAME = "ticktix"
CACHE_FILENAME = "entitlements.json"


# --------------------------------------------------------------------------------------
# The resolved plan
# --------------------------------------------------------------------------------------


@dataclass
class Plan:
    """A plan as this site sees it: the payload, plus when we got it."""

    payload: dict[str, Any]
    fetched_at: datetime | None = None
    #: True when the payload is the empty one, because no plan has ever arrived
    provisioned: bool = False

    # ---------------------------------------------------------------- features

    @property
    def features(self) -> frozenset[str]:
        return frozenset(self.payload.get("features") or ())

    @property
    def products(self) -> dict[str, dict[str, Any]]:
        return self.payload.get("products") or {}

    @property
    def limits(self) -> dict[str, Any]:
        """The raw limits: each value is one row, or a list of rows (D34). Read a limit with
        :meth:`limit_row`, which picks the right row for a company."""
        return self.payload.get("limits") or {}

    def limit_rows(self, key: str) -> list[dict[str, Any]]:
        value = self.limits.get(key)
        if value is None:
            return []
        return [row for row in contract.limit_rows(value) if isinstance(row, dict)]

    def limit_row(self, key: str, company: str | None = None) -> dict[str, Any] | None:
        """The row that applies: the company's own row if it has one, else the site-wide row
        (D34: a limit with ``company`` applies to that company only)."""
        rows = self.limit_rows(key)
        if company:
            for row in rows:
                if row.get("company") == company:
                    return row
        for row in rows:
            if not row.get("company"):
                return row
        return None

    @property
    def overrides(self) -> list[dict[str, Any]]:
        return self.payload.get("overrides") or []

    @property
    def staff_rows(self) -> list[dict[str, Any]]:
        """Ticktix staff for this site: ``{zitadel_id, email, level, via, valid_until}``."""
        return [row for row in (self.payload.get("staff") or []) if isinstance(row, dict)]

    @property
    def staff_ids(self) -> frozenset[str]:
        """The Zitadel IDs of staff whose row has not passed its ``valid_until`` (D27)."""
        now = datetime.now(timezone.utc)
        ids = set()
        for row in self.staff_rows:
            zitadel_id = row.get("zitadel_id")
            if not zitadel_id:
                continue
            until = _parse_datetime(row.get("valid_until"))
            if until is not None and until <= now:
                continue
            ids.add(zitadel_id)
        return frozenset(ids)

    @property
    def staff_org_id(self) -> str | None:
        """The Ticktix staff organisation in Zitadel (WP1 §7.5)."""
        return self.payload.get("staff_org_id")

    @property
    def trials(self) -> list[dict[str, Any]]:
        """One entry per product, active or recently ended or converted (D32)."""
        return [row for row in (self.payload.get("trials") or []) if isinstance(row, dict)]

    @property
    def pending_changes(self) -> list[dict[str, Any]]:
        """Plan changes already booked for a later date: ``{product, plan, on}`` (banner B7)."""
        return [row for row in (self.payload.get("pending_changes") or []) if isinstance(row, dict)]

    @property
    def subscription(self) -> dict[str, Any]:
        return self.payload.get("subscription") or {"state": "active"}

    @property
    def state(self) -> str:
        return self.subscription.get("state") or "active"

    @property
    def hosting(self) -> str:
        return self.payload.get("hosting") or "shared"

    @property
    def brand(self) -> str:
        return (self.payload.get("brand") or {}).get("name") or "Ticktix"

    @property
    def contacts(self) -> dict[str, Any]:
        return self.payload.get("contacts") or {}

    @property
    def plan_ref(self) -> str | None:
        return self.payload.get("plan_ref")

    @property
    def payroll_finish_until(self) -> str | None:
        """Until this date, payroll may be completed for pay periods that ended inside a
        trial or before read-only began (BR-8.1 T7, D14)."""
        return self.payload.get("payroll_finish_until")

    # ---------------------------------------------------------------- freshness

    @property
    def age(self) -> timedelta | None:
        if not self.fetched_at:
            return None
        return datetime.now(timezone.utc) - self.fetched_at

    @property
    def is_fresh(self) -> bool:
        age = self.age
        return age is not None and age < FETCH_TTL

    @property
    def is_stale(self) -> bool:
        """True once the plan is older than the seven-day window. It is still applied."""
        age = self.age
        return age is None or age > STALE_AFTER

    # ---------------------------------------------------------------- overrides

    def override_for(self, key: str) -> dict[str, Any] | None:
        """Return the live override for a key, if there is one.

        An override with an ``until`` date in the past has expired and no longer counts, so
        a temporary switch reverts on its own even if our ERP has not been reached since
        (BR-12.1).
        """
        today = frappe.utils.nowdate()
        for override in self.overrides:
            if override.get("key") != key:
                continue
            until = override.get("until")
            if until and str(until) < today:
                continue
            return override
        return None


def _empty() -> Plan:
    return Plan(payload=contract.empty_plan(), fetched_at=None, provisioned=False)


# --------------------------------------------------------------------------------------
# The file cache
# --------------------------------------------------------------------------------------


def _cache_path() -> str:
    """The cache file's path, outside the client's file area.

    ``public/`` is served, and ``private/`` is reachable through the File doctype's download
    route. A sibling directory is reachable by neither.
    """
    directory = frappe.get_site_path(CACHE_DIRNAME)
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, CACHE_FILENAME)


def _read_file_cache() -> Plan | None:
    path = _cache_path()
    try:
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as handle:
            stored = json.load(handle)
    except Exception:
        # A corrupt cache file is the same as no cache: we fetch, and until a fetch succeeds
        # nothing is on. It must not raise, or every request on the site would fail.
        frappe.log_error(frappe.get_traceback(), "Entitlements: unreadable plan cache")
        return None

    payload = stored.get("payload")
    if not isinstance(payload, dict):
        return None

    fetched_at = None
    if stored.get("fetched_at"):
        try:
            fetched_at = datetime.fromisoformat(stored["fetched_at"])
            if fetched_at.tzinfo is None:
                fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        except ValueError:
            fetched_at = None

    return Plan(payload=payload, fetched_at=fetched_at, provisioned=bool(payload.get("provisioned")))


def _write_file_cache(plan: Plan) -> None:
    path = _cache_path()
    stored = {
        "payload": plan.payload,
        "fetched_at": plan.fetched_at.isoformat() if plan.fetched_at else None,
    }
    # Write to a temporary file and move it into place, so a crash mid-write cannot leave a
    # half-written plan behind.
    temporary = f"{path}.{os.getpid()}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(stored, handle)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: could not write plan cache")
        if os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


# --------------------------------------------------------------------------------------
# The Redis cache
# --------------------------------------------------------------------------------------


def _read_redis_cache() -> Plan | None:
    try:
        stored = frappe.cache().get_value(REDIS_KEY)
    except Exception:
        return None
    if not stored or not isinstance(stored, dict):
        return None

    fetched_at = None
    if stored.get("fetched_at"):
        try:
            fetched_at = datetime.fromisoformat(stored["fetched_at"])
            if fetched_at.tzinfo is None:
                fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        except ValueError:
            fetched_at = None

    payload = stored.get("payload")
    if not isinstance(payload, dict):
        return None

    return Plan(payload=payload, fetched_at=fetched_at, provisioned=bool(payload.get("provisioned")))


def _write_redis_cache(plan: Plan) -> None:
    try:
        frappe.cache().set_value(
            REDIS_KEY,
            {
                "payload": plan.payload,
                "fetched_at": plan.fetched_at.isoformat() if plan.fetched_at else None,
            },
            expires_in_sec=REDIS_TTL,
        )
    except Exception:
        # Redis being unavailable costs us speed, not correctness: the file cache still has
        # the plan.
        pass


# --------------------------------------------------------------------------------------
# Getting the plan
# --------------------------------------------------------------------------------------


def get_plan(*, allow_fetch: bool = True) -> Plan:
    """Return the plan in force on this site.

    This is on the hot path of every request, so the usual case is one Redis read.

    Order: the request-local copy, then Redis, then the file. A plan older than
    :data:`FETCH_TTL` schedules a background fetch and is used meanwhile, so a slow or
    unreachable ERP never makes the client wait.
    """
    cached = getattr(frappe.local, "ticktix_plan", None)
    if cached is not None:
        return cached

    plan = _read_redis_cache()
    if plan is None:
        plan = _read_file_cache()
        if plan is not None:
            _write_redis_cache(plan)

    if plan is None:
        plan = _empty()

    if allow_fetch and not plan.is_fresh:
        _schedule_fetch()

    frappe.local.ticktix_plan = plan
    return plan


def _schedule_fetch() -> None:
    """Queue a fetch, at most one at a time.

    A short-lived Redis lock means a burst of requests on a cold cache causes one fetch, not
    one per request.
    """
    try:
        cache = frappe.cache()
        if cache.get_value(REDIS_FETCH_LOCK):
            return
        cache.set_value(REDIS_FETCH_LOCK, 1, expires_in_sec=60)
    except Exception:
        return

    try:
        frappe.enqueue(
            "frappe_ticktix.plugins.entitlements.plan.fetch",
            queue="short",
            enqueue_after_commit=True,
            job_id=f"ticktix-entitlements-fetch-{frappe.local.site}",
            deduplicate=True,
        )
    except Exception:
        # No worker available, for instance during a bench command. Fetch in line instead,
        # so a command-line job still gets a plan.
        try:
            fetch()
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Entitlements: plan fetch failed")


def fetch() -> Plan:
    """Fetch the plan from our ERP and cache it.

    Returns the plan now in force: the new one if the fetch worked, the cached one if it did
    not. Never raises, and never clears the cache on failure.
    """
    config = get_control_config()
    if not (config["url"] and config["site_id"] and config["secret"]):
        # The site has no bootstrap keys, so it has never been provisioned. Nothing is on,
        # and banner B8 shows. This is not a failure to report: a brand-new site is here
        # until Press sets its keys.
        return get_plan(allow_fetch=False)

    body_payload = {
        "schema_version": contract.SCHEMA_VERSION,
        "site_id": config["site_id"],
        "app_version": _app_version(),
    }
    headers, body = contract.signed_headers(config["site_id"], config["secret"], body_payload)
    url = f"{config['url']}/api/method/ticktix_control.api.get_entitlements"

    try:
        import requests

        response = requests.post(url, data=body, headers=headers, timeout=10)
        response.raise_for_status()
        # Our ERP signs its reply with this site's secret. An unsigned or badly signed reply
        # is a failed fetch, so the cached plan stays: a wrong URL, a DNS fault or a
        # man-in-the-middle cannot serve "everything on" (WP1 §4.2, code review CS-3).
        message = contract.verify_reply(
            config["site_id"],
            config["secret"],
            response.headers,
            response.content,
            accept_also=config.get("previous_secret"),
        )
        payload = contract.validate_plan_payload(message)
    except Exception as error:
        _report_fetch_failure(error)
        return get_plan(allow_fetch=False)

    previous = get_plan(allow_fetch=False)
    plan = Plan(payload=payload, fetched_at=datetime.now(timezone.utc), provisioned=True)
    _write_file_cache(plan)
    _write_redis_cache(plan)
    frappe.local.ticktix_plan = plan

    try:
        frappe.cache().delete_value(REDIS_FETCH_LOCK)
    except Exception:
        pass

    if _materially_changed(previous, plan):
        _on_change(previous, plan)

    # Staff no longer on the list are signed out at once, not at the next hourly run
    # (WP1 §7.7).
    try:
        from frappe_ticktix.plugins.entitlements import staff

        staff.enforce_staff(plan)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: enforcing the staff list failed")

    return plan


def _materially_changed(before: Plan, after: Plan) -> bool:
    """True when the new plan gives the client something different.

    ``issued_at`` moves on every fetch, so comparing whole payloads would call this twelve
    times an hour for nothing. Only what the site enforces counts.
    """
    def shape(plan: Plan) -> tuple:
        return (
            plan.provisioned,
            plan.state,
            plan.hosting,
            tuple(sorted(plan.features)),
            tuple(sorted((k, str(v)) for k, v in plan.limits.items())),
            tuple(sorted(plan.staff_ids)),
            tuple(sorted((k, str(v.get("plan"))) for k, v in plan.products.items())),
            str(plan.payroll_finish_until),
            tuple(sorted((str(t.get("product")), str(t.get("status"))) for t in plan.trials)),
        )

    return shape(before) != shape(after)


def _on_change(before: Plan, after: Plan) -> None:
    """React to a plan that has actually changed.

    Two things cannot wait for the next save or the next request:

    * **settings the client is no longer entitled to.** A downgraded client's HR Settings
      still has live tracking switched on until somebody opens the screen, so the plan's
      values are put back now (BR-15.2).
    * **records above a new, lower cap.** A downgrade freezes what is over the cap, leaving
      it read-only and exportable rather than deleting it (D13, BRL-8).
    * **the menus.** Frappe caches the boot payload and the desktop icons per user, so a
      client who has just bought a product would keep yesterday's sidebar until their
      session rolled over. Thrown away here and on "refresh now" (D19, navigation §6).
    """
    frappe.logger("entitlements").info(
        f"Plan changed: state {before.state} -> {after.state}, "
        f"{len(before.features)} -> {len(after.features)} features"
    )

    try:
        from frappe_ticktix.plugins.entitlements.guards import settings

        settings.on_plan_change()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: applying settings failed")

    try:
        # WP5 §8.1: freeze, unfreeze and the one-off downgrade actions, in a background job
        from frappe_ticktix.plugins.limits.handlers import limits_on_plan_change

        limits_on_plan_change(before, after)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: applying the freeze failed")

    try:
        # WP6 §4: pause or resume automations; refresh the banners
        from frappe_ticktix.plugins.lifecycle import automations

        automations.on_plan_change(before, after)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: pausing automations failed")

    try:
        # WP7 §8: template rows, form scripts, site records, WhatsApp notifications
        from frappe_ticktix.plugins.work_site import plan_change

        plan_change.apply(before, after)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: WP7 plan change failed")

    try:
        from frappe_ticktix.custom.feature_fields import apply_feature_field_visibility

        apply_feature_field_visibility()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: hiding feature fields failed")

    try:
        from frappe_ticktix.plugins.entitlements.guards import navigation

        navigation.clear_navigation_cache()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: clearing the menus failed")


def _report_fetch_failure(error: Exception) -> None:
    """Log a failed fetch, and raise alert A3 once the plan is stale.

    Deliberately quiet while the cache is fresh: our ERP being briefly unreachable is normal
    and the client is unaffected. It becomes an alert when the plan is old enough that we are
    running on trust (BR-15.3, alert A3).
    """
    plan = get_plan(allow_fetch=False)
    frappe.logger("entitlements").warning(
        f"Plan fetch failed ({error}); running on a cached plan, age {plan.age}"
    )

    if plan.is_stale:
        frappe.log_error(
            f"This site has not fetched its plan for over {STALE_AFTER.days} days. "
            f"The last known plan is still being applied. Last error: {error}",
            "Entitlements: plan is stale (A3)",
        )


def _app_version() -> str:
    try:
        from frappe_ticktix import __version__

        return __version__
    except Exception:
        return "unknown"


def invalidate() -> None:
    """Drop the cached plan so the next read fetches a fresh one.

    Called by the signed "refresh now" endpoint when ops changes anything for this client, so
    the change applies in seconds rather than waiting out the five-minute fetch (TN §7.4).
    """
    frappe.local.ticktix_plan = None
    try:
        frappe.cache().delete_value(REDIS_KEY)
        frappe.cache().delete_value(REDIS_FETCH_LOCK)
    except Exception:
        pass


def is_provisioned() -> bool:
    """True once this site has been given a plan at least once.

    A site that has never been given one shows banner B8 to everyone but Ticktix staff, and
    no feature resolves (TN §2.1).
    """
    return get_plan().provisioned


def is_stale() -> bool:
    """True when the plan in force is older than the seven-day window."""
    return get_plan().is_stale


def status(refresh: bool = False) -> dict[str, Any]:
    """What plan this site is on, in a form that prints.

    For the command line and for support. :func:`fetch` and :func:`get_plan` return the
    ``Plan`` object, which ``bench execute`` cannot serialise, so asking "what is this site
    on" through them gives a wall of traceback around a perfectly good answer.

        bench --site <site> execute frappe_ticktix.plugins.entitlements.plan.status
    """
    if refresh:
        invalidate()
        fetch()

    plan = get_plan()

    return {
        "provisioned": plan.provisioned,
        "plan_ref": plan.plan_ref,
        "state": plan.state,
        "hosting": plan.hosting,
        "brand": plan.brand,
        "products": {
            code: {
                "plan": bought.get("plan_label") or bought.get("plan"),
                "meter": bought.get("meter"),
                "included": bought.get("included"),
                "hard_cap": bought.get("hard_cap"),
                "band_max": bought.get("band_max"),
            }
            for code, bought in (plan.products or {}).items()
        },
        "features": sorted(plan.features),
        "limits": {
            key: [
                f"{row.get('value')} ({row.get('behaviour')})"
                + (f" for {row['company']}" if row.get("company") else "")
                for row in plan.limit_rows(key)
            ]
            for key in plan.limits
        },
        "overrides": [o.get("key") for o in plan.overrides],
        "trials": [f"{t.get('product')}: {t.get('status')}" for t in plan.trials],
        "pending_changes": plan.pending_changes,
        "staff": sorted(plan.staff_ids),
        "fetched_at": plan.fetched_at.isoformat() if plan.fetched_at else None,
        "age_seconds": int(plan.age.total_seconds()) if plan.age else None,
        "is_fresh": plan.is_fresh,
        "is_stale": plan.is_stale,
    }


def _parse_datetime(value: Any) -> datetime | None:
    """An ISO date-time from the plan, as an aware datetime, or None. A bare date means the
    end of that day (UTC), so a row valid "until" a date stays valid all that day."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if len(str(value)) == 10:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed
