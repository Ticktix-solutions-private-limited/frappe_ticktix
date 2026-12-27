"""
The site's own entitlement endpoints.

Two kinds, with very different callers:

* :func:`refresh` is called by **our ERP**, signed with this site's secret. It is how an ops
  change reaches a client in seconds instead of waiting out the five-minute fetch (TN §7.4
  flow 2). It authenticates by signature, not by login, so it is open to guests and rate
  limited.
* :func:`plan_and_usage` is called by **the client's own administrators**, from the Plan and
  Usage page. It returns what they have, what they have used, and the definition of every
  meter, so an invoice is never a surprise (BR-9).

Ordinary users get nothing about billing from here. They only ever see the "not on your plan"
message when they meet a feature that is off (BR-9.4).
"""

from __future__ import annotations

import math
from typing import Any

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import add_months, get_first_day, nowdate

from frappe_ticktix.config.config_manager import get_control_config
from frappe_ticktix.plugins.entitlements import checks, contract, messages, registry
from frappe_ticktix.plugins.entitlements.meters import counters
from frappe_ticktix.plugins.entitlements.plan import fetch, get_plan, invalidate


# --------------------------------------------------------------------------------------
# Our ERP -> this site
# --------------------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=60, methods="POST")
def refresh() -> dict[str, Any]:
    """Drop the cached plan and fetch a fresh one now.

    Called by our ERP whenever ops changes anything for this client: their plan, an override,
    a trial, or a lifecycle state. The caller proves itself with this site's secret, so there
    is no login involved and the endpoint is open to guests.

    A bad signature, a stale clock or an unknown site is refused with 403. We do not say
    which, because that would help someone work out a valid request.
    """
    config = get_control_config()
    request = frappe.local.request

    if not config["secret"]:
        # Never provisioned, so there is nothing to refresh and no secret to check against.
        frappe.throw(_("This site is not set up yet."), frappe.PermissionError)

    site_header = request.headers.get(contract.HEADER_SITE)
    if site_header != config["site_id"]:
        _refuse()

    try:
        contract.verify(
            config["secret"],
            request.headers.get(contract.HEADER_TIMESTAMP, ""),
            request.headers.get(contract.HEADER_SIGNATURE, ""),
            request.get_data(),
            accept_also=config["previous_secret"],
        )
    except contract.SignatureError:
        _refuse()

    invalidate()
    plan = fetch()

    return {
        "ok": True,
        "plan_ref": plan.plan_ref,
        "state": plan.state,
        "fetched_at": plan.fetched_at.isoformat() if plan.fetched_at else None,
    }


def _refuse() -> None:
    """Refuse a signed call without saying what was wrong with it."""
    frappe.local.response["http_status_code"] = 403
    frappe.throw(_("Not allowed."), frappe.PermissionError)


# --------------------------------------------------------------------------------------
# The client's administrators
# --------------------------------------------------------------------------------------


@frappe.whitelist()
def plan_and_usage() -> dict[str, Any]:
    """What this client has, what they have used, and what it means (BR-9).

    Returned for the client's administrators only. Every number here is the same number the
    invoice is built from, which is the point: every invoice line traces to a figure the
    client can see on their own site (BRL-12).

    Prices are deliberately absent. The site receives only what it enforces, never prices
    (§16), so "how much will this cost" is answered by the invoice and the website, not here.
    """
    _only_for_admin()

    plan = get_plan()
    products = []

    for code, bought in (plan.products or {}).items():
        product = registry.PRODUCTS_BY_CODE.get(code)
        meter_key = bought.get("meter") or (product.meter if product else None)
        meter = registry.METERS_BY_KEY.get(meter_key or "")

        included = bought.get("included")
        hard_cap = bought.get("hard_cap")
        free_units = bought.get("free_units")
        band_max = bought.get("band_max")
        used = counters.count(meter_key) if meter_key else 0

        # The one figure that matters to the client: what are they allowed, and on what terms.
        allowance = hard_cap if hard_cap is not None else (band_max or included or free_units)

        products.append(
            {
                "product": code,
                "product_label": _(product.label) if product else code,
                # The plan's own name ("Starter"), not its payload name ("starter")
                "plan": bought.get("plan_label") or bought.get("plan"),
                "meter": meter_key,
                "meter_label": _(meter.label) if meter else meter_key,
                # The one written definition, the same wording as on the invoice and in the
                # contract (BR-3).
                "meter_definition": _(meter.definition) if meter else "",
                "basis": meter.basis if meter else None,
                "used": used,
                "included": included,
                "free_units": free_units,
                "hard_cap": hard_cap,
                "is_free": messages.is_free(bought),
                "band_max": band_max,
                "allowance": allowance,
                "at_percent": round(used / allowance * 100, 1) if allowance else None,
            }
        )

    limits = []
    for key in plan.limits or {}:
        # A key can have a site-wide row and per-company rows (D34): one line each.
        for row in plan.limit_rows(key):
            company = row.get("company") or None
            limits.append(_limit_line(key, company))

    return {
        "brand": plan.brand,
        "provisioned": plan.provisioned,
        "plan_ref": plan.plan_ref,
        "subscription": plan.subscription,
        "trials": [
            {**t, "plan_label": plan_name(t.get("plan")), "previous_plan_label": plan_name(t.get("previous_plan"))}
            for t in (plan.trials or [])
        ],
        "pending_changes": plan.pending_changes,
        "payroll_finish_until": plan.payroll_finish_until,
        "hosting": plan.hosting,
        "contacts": plan.contacts,
        "products": products,
        "limits": limits,
        "features": _feature_list(plan),
        "banners": banners(),
        # Where the plan came from, and how fresh it is. Shown to an administrator because a
        # stale plan is a thing we owe them an explanation for (BR-15.3).
        "plan_fetched_at": plan.fetched_at.isoformat() if plan.fetched_at else None,
        "plan_is_stale": plan.is_stale,
    }


def _feature_list(plan) -> list[dict[str, Any]]:
    """Which features are on, in the words the website uses (BR-9.1).

    Returned sorted by product and then by label, which is the order the page groups them
    in. Sorted here on a key rather than by the caller, because these are dicts and a bare
    ``sorted()`` over them cannot compare one to another.
    """
    on = []
    for feature in registry.FEATURES:
        if feature.staff_only:
            continue
        if not checks.has_feature(feature.key, plan=plan):
            continue
        on.append(
            {
                "key": feature.key,
                "label": _(feature.label),
                "product": feature.product,
                "product_label": _group_label(feature.product),
            }
        )
    return sorted(on, key=lambda f: (f["product_label"], f["label"]))


#: Feature groups that are not products of their own
OTHER_GROUPS = {"custom": "Customisation", "platform": "Platform"}


def _group_label(code: str) -> str:
    """The heading a feature is listed under on the Plan and Usage page."""
    product = registry.PRODUCTS_BY_CODE.get(code)
    if product:
        return _(product.label)
    return _(OTHER_GROUPS.get(code, code.replace("_", " ").title()))


@frappe.whitelist()
def monthly_history(months: int = 12) -> list[dict[str, Any]]:
    """The last twelve months of billable counts (BR-9.2).

    Read from this site's own snapshots, so the client sees the figures their invoices were
    built from without asking us for them.
    """
    _only_for_admin()

    from frappe_ticktix.plugins.entitlements.meters import snapshot

    return snapshot.monthly_history(months=int(months))


@frappe.whitelist()
def lock_message(key: str = "") -> str:
    """The M1 or M2 text for ``/app/plan-locked`` and ``/not-in-plan`` (WP2 §8.4).

    Text only. M2 goes to the client's administrator and names only the product the key
    belongs to; everyone else gets M1.
    """
    if frappe.session.user == "Guest":
        frappe.throw(_("Please sign in."), frappe.PermissionError)
    if key not in registry.FEATURES_BY_KEY:
        return _("This is not included in your plan.")
    return messages.feature_refused(key)


def _only_for_admin() -> None:
    """Billing information is for the client's administrators and for us, nobody else.

    Ordinary users see nothing about billing: only the "not on your plan" message when they
    meet a feature that is off (BR-9.4).
    """
    if checks.is_staff():
        return
    if "System Manager" not in frappe.get_roles():
        frappe.throw(
            _("Your plan and usage are shown to your administrators."), frappe.PermissionError
        )


# --------------------------------------------------------------------------------------
# Banners
# --------------------------------------------------------------------------------------



def _limit_line(key: str, company: str | None) -> dict[str, Any]:
    """One limit as the Plan and Usage page shows it: for the site, or for one company."""
    resolved = checks.get_limit(key, company=company)
    definition = registry.LIMITS_BY_KEY.get(key)
    used = counters.count(key, company=company)
    value = resolved["value"] if resolved else None
    return {
        "limit": key,
        "company": company,
        "label": _(definition.label) if definition else key,
        "definition": _(definition.definition) if definition else "",
        "unit": definition.unit if definition else "",
        "value": value,
        "behaviour": resolved["behaviour"] if resolved else "unlimited",
        "used": used,
        "at_percent": round(used / value * 100, 1) if value else None,
    }

def banners() -> list[dict[str, Any]]:
    """The banners this user should see right now, in Appendix B order.

    Worked out on the server, not in the browser, so the mobile app, the portals and the desk
    all show the same thing (BR-16). Each one carries its code, so a client can quote it to
    support and we know exactly which rule they met. Our own ERP has no plan, so no banners.
    """
    if checks.is_control_plane():
        return []
    plan = get_plan()
    is_admin = "System Manager" in frappe.get_roles() or checks.is_staff()
    shown: list[dict[str, Any]] = []

    def add(code: str, variant: str | None = None, **context: Any) -> None:
        audience = messages.BANNERS[code][0]
        if audience == "admin" and not is_admin:
            return
        action = messages.BANNER_ACTIONS.get(code)

        # Filled through messages.fill, which leaves an unknown placeholder empty rather
        # than raising. A banner exists to explain something to a client; it must not be
        # able to take the page down because one of its links has nothing to point at yet.
        label = messages.fill(action[0], **context) if action else None
        route = messages.fill(action[1], **context) if action else None

        # A link whose placeholder came back empty is no link at all. The label goes with
        # it, rather than showing the client a button that does nothing — which is worse
        # than showing none, because they will press it.
        if not route:
            label = None

        shown.append(
            {
                "code": code,
                "message": messages.render(f"{code}:{variant}" if variant else code, **context),
                "action_label": label or None,
                "action_route": route or None,
            }
        )

    # B8: never been given a plan. Shown to everyone but Ticktix staff, and nothing else
    # matters until it is resolved.
    if not plan.provisioned:
        if not checks.is_staff():
            add("B8")
        return shown

    subscription = plan.subscription
    # The oldest overdue invoice, as an object (WP1 §4.1, WP4 §4.7). The amount arrives as a
    # plain number and is formatted here, with its currency (Appendix B.1).
    invoice = subscription.get("invoice") or {}
    number = invoice.get("number")
    amount = _money(invoice.get("amount"), invoice.get("currency"))

    # B4, B5, B5a: the unpaid-invoice lifecycle (D14)
    state = plan.state
    if state == "grace":
        add(
            "B4",
            number=number,
            amount=amount,
            due_date=_date(invoice.get("due_date") or subscription.get("due_date")),
            grace_end=_date(subscription.get("grace_end")),
        )
    elif state == "read_only" and not number:
        # No invoice to name or pay (D78): B5 and B5a would print blanks
        add("B5b")
    elif state == "read_only":
        add(
            "B5",
            number=number,
            # the last day of read-only: payroll for periods ending by then can be finished
            # (D14, WP6 §3.5)
            payroll_date=_date(subscription.get("readonly_end")),
        )
        add(
            "B5a",
            number=number,
            amount=amount,
            readonly_end=_date(subscription.get("readonly_end")),
        )

    # B6: a trial ending within seven days (D17, WP6 §6.2), one per product (D32). Worked
    # out from ``ends_on``: the ERP never sends ``notice_due``, so waiting for it meant B6
    # never showed (browser check, 14 Dec 2026). ``notice_due`` is still honoured if sent.
    for live_trial in checks.trials(plan=plan, status="active"):
        if live_trial.get("notice_due") or _ends_within(live_trial.get("ends_on"), TRIAL_NOTICE_DAYS):
            add(
                "B6",
                plan=plan_name(live_trial.get("plan")),
                date=_date(live_trial.get("ends_on")),
                previous_plan=plan_name(live_trial.get("previous_plan")),
            )

    # B9: a trial that ended without converting (BR-8.1 T6), one per product (D32)
    for ended in checks.trials(plan=plan, status="ended"):
        if ended.get("acknowledged"):
            continue
        add(
            "B9",
            # D79: with nothing made read-only, the sentence about choosing has no count
            variant=None if ended.get("frozen_count") else "nothing_frozen",
            plan=plan_name(ended.get("plan")),
            previous_plan=plan_name(ended.get("previous_plan")),
            n=ended.get("frozen_count"),
            units=ended.get("frozen_units"),
            date=_date(ended.get("ends_on")),
            payroll_date=_date(plan.payroll_finish_until),
        )

    shown.extend(_limit_banners(plan, is_admin=is_admin))
    return shown


#: D17: the trial-ending notice starts seven days before the end
TRIAL_NOTICE_DAYS = 7


def _new_block_this_month(key: str) -> bool:
    """True when the count is in more blocks than last month was billed for.

    Last month's figure is its highest daily reading, stored in the database (WP3 §4.1), the
    same figure our ERP bills from. Not the Redis notices: a cleared cache (any deploy) lost
    them, so B3 vanished and could come back the next month as new (browser check, 14 Dec
    2026). A client who has sat at two blocks since October sees nothing in December; a new
    site with no history sees B3 once it is above its included quantity.
    """
    from frappe_ticktix.plugins.entitlements.meters import snapshot, thresholds

    try:
        state = thresholds.status(key, None)
    except Exception:
        return False
    if not state.blocks or state.included is None or not state.block:
        return False
    last_month = str(get_first_day(add_months(nowdate(), -1)))
    before = snapshot.monthly_value(key, last_month)
    blocks_before = math.ceil(max(0.0, before - state.included) / state.block)
    return state.blocks > blocks_before


def _ends_within(ends_on: Any, days: int) -> bool:
    """True when ``ends_on`` is today or within the next ``days`` days."""
    if not ends_on:
        return False
    from frappe.utils import date_diff, getdate, nowdate

    left = date_diff(getdate(ends_on), getdate(nowdate()))
    return 0 <= left <= days


def plan_name(payload_name: str | None) -> str:
    """A plan as the client reads it. Trials carry only the payload name ("workforce"), and
    every published label is that name in title case ("Workforce")."""
    return _((payload_name or "").replace("_", " ").replace("-", " ").title())


def _limit_banners(plan, *, is_admin: bool) -> list[dict[str, Any]]:
    """B1, B2 and B3: approaching a limit, over an included quantity, or a new asset band."""
    if not is_admin:
        return []

    shown: list[dict[str, Any]] = []

    for code, bought in (plan.products or {}).items():
        meter_key = bought.get("meter")
        if not meter_key:
            continue
        meter = registry.METERS_BY_KEY.get(meter_key)
        units = _(meter.label).lower() if meter else meter_key
        # A count of people or records is whole: "8", not "8.0" (browser check, 14 Dec 2026)
        used = counters.count(meter_key)
        used = int(used) if float(used).is_integer() else used

        hard_cap = bought.get("hard_cap")
        included = bought.get("included") or bought.get("free_units")

        # B1: 80% of a cap the client cannot go past
        if hard_cap and used >= hard_cap * 0.8:
            shown.append(
                {
                    "code": "B1",
                    "message": messages.render(
                        "B1", n=used, limit=hard_cap, units=units,
                        plan=bought.get("plan_label") or plan_name(bought.get("plan")),
                    ),
                    "action_label": _("See usage"),
                    "action_route": messages.PLAN_AND_USAGE,
                }
            )

        # B2: above an included quantity on a paid plan. Not a warning: the client is told
        # the extra is charged from the next invoice (BRL-5). Never the price (D84): the
        # published prices are behind See prices; a contract plan points to the contract.
        elif included and used > included:
            block = int(bought.get("block") or 1)
            contract = bool(bought.get("contract_price"))
            key = "B2" + (":block" if block > 1 else "") + (":contract" if contract else "")
            prices = "" if contract else messages.fill("{plans_link}")
            shown.append(
                {
                    "code": "B2",
                    "message": messages.render(key, n=used, units=units, included=included,
                                               over=used - included, block=block),
                    "action_label": _("See prices") if prices else _("See usage"),
                    "action_route": prices or messages.PLAN_AND_USAGE,
                }
            )

        # B3: the asset count crossed into a new block of 100 above the included quantity
        # this month (D42, WP6 §6). The site detects it (WP5: "Detects (block)"); the ERP
        # never sent the ``band_changed_to`` this used to wait for, so B3 never showed
        # (browser check, 14 Dec 2026). The block is billed from the first of next month.
        if meter_key == "asset.count" and _new_block_this_month(meter_key):
            shown.append(
                {
                    "code": "B3",
                    "message": messages.render(
                        "B3",
                        n=used,
                        date=_date(get_first_day(add_months(nowdate(), 1))),
                    ),
                    "action_label": None,
                    "action_route": None,
                }
            )

    # Storage, which is a ceiling rather than a product meter (D16)
    storage = checks.get_limit("platform.storage_gb")
    if storage:
        used = counters.count("platform.storage_gb")
        if used >= storage["value"] * (storage.get("warn_at") or 0.8):
            shown.append(
                {
                    "code": "B1",
                    "message": messages.render(
                        "B1",
                        n=f"{used:.1f} GB",
                        limit=f"{storage['value']} GB",
                        units=_("file storage"),
                        plan="",
                    ),
                    "action_label": _("See usage"),
                    "action_route": messages.PLAN_AND_USAGE,
                }
            )

    return shown


def _money(amount: Any, currency: str | None) -> str | None:
    """An invoice amount in the client's own currency, never a bare number (Appendix B.1)."""
    if amount in (None, ""):
        return None
    return frappe.utils.fmt_money(amount, currency=currency)


def _date(value: Any) -> str:
    """Format a date as day, month in words, year: 7 December 2026.

    Never all numbers, because 07/12 reads differently to an Indian and a British reader
    (Appendix B.1).
    """
    if not value:
        return ""
    try:
        return frappe.utils.formatdate(value, "d MMMM yyyy")
    except Exception:
        return str(value)
