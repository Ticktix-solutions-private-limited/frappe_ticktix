"""
Thresholds: 80%, 100%, above the included quantity, and a new block of 100 assets (WP3 §10).

Detection only. WP3 never shows a message and never refuses: refusing at a cap is WP5, the
banners and admin notices are WP6, and the sales and ops alerts are our ERP's (A1, A6), fed
by the ``notices`` sent in the usage report.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass

import frappe
from frappe.utils import get_first_day, getdate, now, nowdate

from frappe_ticktix.plugins.entitlements.meters import common, counters

NOTICES = "ticktix:meter_notices"
ASSET_PEAK = "ticktix:asset_peak:{day}"

#: The limit that sets a meter's threshold, where it is not the meter's own key
LIMIT_FOR = {
    "helpdesk.tickets": "helpdesk.tickets_per_month",
    "crm.leads": "crm.leads_per_month",
    "email.outgoing": "email.outgoing_per_month",
}

#: Assets are billed in blocks above the included quantity (D42)
DEFAULT_BLOCK = {"asset.count": 100}


@dataclass
class MeterStatus:
    key: str
    company: str | None
    value: float
    month_value: float | None
    limit: float | None
    included: float | None
    hard_cap: float | None
    block: int | None
    pct: float | None
    level: str
    blocks: int | None
    warn_at: float = 0.8

    def as_dict(self):
        return asdict(self)


def _product_for(key: str) -> dict | None:
    from frappe_ticktix.plugins.entitlements.checks import get_plan

    for product in (get_plan().products or {}).values():
        if isinstance(product, dict) and product.get("meter") == key:
            return product
    return None


def status(key: str, company: str | None = None, *, with_month: bool = False) -> MeterStatus:
    """Where a meter stands against its threshold (§10.2, §10.3)."""
    from frappe_ticktix.plugins.entitlements.checks import get_plan

    if key not in common.PER_COMPANY:
        company = None
    value = counters.count(key, company=company)
    month_value = None
    if with_month:
        from frappe_ticktix.plugins.entitlements.meters import snapshot

        month_value = snapshot.month_value(key, company)

    limit_key = LIMIT_FOR.get(key, key)
    plan = get_plan()
    raw = plan.limit_row(limit_key, company)
    limit = threshold = included = hard_cap = None
    block = None
    warn_at = 0.8

    if raw is not None:
        # 1. A limit row decides, "unlimited" meaning measured with no threshold (D38)
        if raw.get("behaviour") != "unlimited" and raw.get("value") not in (None, ""):
            limit = threshold = float(raw["value"])
            if raw.get("warn_at_pct"):
                warn_at = float(raw["warn_at_pct"]) / 100
    else:
        # 2. The product whose meter this is: its free cap, else its included quantity
        product = _product_for(key)
        if product:
            hard_cap = product.get("hard_cap")
            included = product.get("included") or product.get("free_units") or product.get("band_max")
            threshold = hard_cap if hard_cap is not None else included
            if hard_cap is None and included is not None:
                block = product.get("block") or DEFAULT_BLOCK.get(key)

    pct = (value / threshold) if threshold else None
    level = "ok"
    if threshold:
        if value >= threshold:
            level = "full"
        elif value >= warn_at * threshold:
            level = "warn"
    if included is not None and hard_cap is None and value > included:
        level = "over_included"
    blocks = math.ceil(max(0.0, value - included) / block) if (block and included is not None) else None

    return MeterStatus(
        key=key,
        company=company,
        value=value,
        month_value=month_value,
        limit=limit,
        included=float(included) if included is not None else None,
        hard_cap=float(hard_cap) if hard_cap is not None else None,
        block=block,
        pct=round(pct, 4) if pct is not None else None,
        level=level,
        blocks=blocks,
        warn_at=warn_at,
    )


def kinds(state: MeterStatus) -> list[str]:
    """The notice kinds this state has crossed."""
    out = []
    threshold = state.limit if state.limit is not None else (state.hard_cap if state.hard_cap is not None else state.included)
    if threshold:
        if state.value >= state.warn_at * threshold:
            out.append("pct80")
        if state.value >= threshold:
            out.append("pct100")
    if state.included is not None and state.hard_cap is None and state.value > state.included:
        out.append("over_included")
    if state.blocks:
        out.append("block")
    return out


def notices() -> list[dict]:
    """The current threshold states, live, for WP6's banners B1–B3 (never from Redis)."""
    out = []
    for key, company in _targets():
        try:
            state = status(key, company)
        except Exception:
            continue
        for kind in kinds(state):
            out.append(_notice(state, kind))
    return out


def _notice(state: MeterStatus, kind: str) -> dict:
    limit = state.limit if state.limit is not None else (state.hard_cap if state.hard_cap is not None else state.included)
    return {
        "key": state.key,
        "company": state.company or "",
        "kind": kind,
        "value": state.value,
        "limit": limit,
        "blocks": state.blocks if kind == "block" else None,
        "at": now(),
    }


def _targets():
    companies = common.companies()
    for key in common.METER_KEYS:
        yield key, None
        if key in common.PER_COMPANY and len(companies) > 1:
            for company in companies:
                yield key, company


def evaluate_key(key: str, company: str | None = None) -> list[dict]:
    """Store notices not seen yet this month and ask for a threshold report (§10.4)."""
    state = status(key, company)
    month = str(get_first_day(getdate(nowdate())))
    new = []
    for kind in kinds(state):
        notice = _notice(state, kind)
        field = "|".join(
            [key, notice["company"], kind, month, str(notice["blocks"] if kind == "block" else "")]
        )
        if frappe.cache.hget(NOTICES, field):
            continue
        frappe.cache.hset(NOTICES, field, json.dumps(notice, default=str))
        new.append(notice)
    if new:
        _enqueue_report()
    return new


def evaluate() -> list[dict]:
    new = []
    for key, company in _targets():
        try:
            new += evaluate_key(key, company)
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Entitlements: threshold {key} failed")
    return new


def notices_between(from_date, to_date) -> list[dict]:
    """The notices stored for the report window (§9.1)."""
    out = []
    for raw in (frappe.cache.hgetall(NOTICES) or {}).values():
        try:
            notice = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if str(from_date) <= str(notice.get("at", ""))[:10] <= str(to_date):
            out.append(notice)
    return out


def _enqueue_report() -> None:
    frappe.enqueue(
        "frappe_ticktix.plugins.entitlements.meters.reporter.threshold_report",
        queue="short",
        job_id="ticktix_usage_threshold",
        deduplicate=True,
        enqueue_after_commit=True,
    )


def enqueue(key: str, company: str | None) -> None:
    """Evaluate one key after a change that can raise it, without slowing the save."""
    frappe.enqueue(
        "frappe_ticktix.plugins.entitlements.meters.thresholds.evaluate_key",
        queue="short",
        key=key,
        company=company,
        job_id=f"ticktix_threshold:{key}:{company or ''}",
        deduplicate=True,
        enqueue_after_commit=True,
    )


# --------------------------------------------------------------------------------------
# Intra-day asset peak (§4.4)
# --------------------------------------------------------------------------------------


def record_asset_peak(company: str | None) -> None:
    """Keep the day's highest asset count in Redis. Losing Redis loses only the intra-day peak."""
    name = ASSET_PEAK.format(day=nowdate())
    for target in {company or "", ""}:
        value = counters.asset_count(target or None)
        current = frappe.cache.hget(name, target)
        if current is None or int(current) < value:
            frappe.cache.hset(name, target, value)


def asset_peak(day, company: str | None) -> int:
    try:
        value = frappe.cache.hget(ASSET_PEAK.format(day=getdate(day)), company or "")
        return int(value or 0)
    except Exception:
        return 0
