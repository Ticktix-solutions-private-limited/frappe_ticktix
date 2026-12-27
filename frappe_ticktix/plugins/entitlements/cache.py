"""
The per-request memo.

A request can ask ``has_feature`` a hundred times, and every answer is the same for the
length of that request. The whole entitlement budget is 20 ms per request (§11), so the
answers are remembered: whether this user is staff, how many employees there are, which
module a doctype belongs to, whether an app is installed.

Everything lives in **one dict** on ``frappe.local``, rather than one attribute per key.
``frappe.local`` is a werkzeug local proxy, which has no ``__dict__``, so attributes cannot
be listed and a cache spread across them cannot be cleared. One dict can be cleared by
prefix, which is what a plan change needs to do.

It is deliberately request-scoped and not shared. A figure that mattered a moment ago on
another request is not a figure to bill on; the durable cache is the plan itself
(:mod:`frappe_ticktix.plugins.entitlements.plan`).
"""

from __future__ import annotations

from typing import Any

import frappe

ATTRIBUTE = "ticktix_cache"

#: Sentinel, so that a remembered ``None`` or ``False`` is not mistaken for a cache miss.
MISSING = object()


def store() -> dict[str, Any]:
    """The dict for this request, created on first use."""
    memo = getattr(frappe.local, ATTRIBUTE, None)
    if memo is None:
        memo = {}
        setattr(frappe.local, ATTRIBUTE, memo)
    return memo


def get(key: str, default: Any = MISSING) -> Any:
    """What was remembered for this key, or ``default``."""
    return store().get(key, default)


def set(key: str, value: Any) -> Any:  # noqa: A001 - mirrors dict.set naming on purpose
    """Remember a value for the rest of this request, and return it."""
    store()[key] = value
    return value


def clear(prefix: str | None = None) -> int:
    """Forget everything, or everything under one prefix. Returns how many were forgotten.

    Called when the plan changes mid-request, so the rest of that request sees the new plan
    rather than the one it started with.
    """
    memo = store()

    if prefix is None:
        count = len(memo)
        memo.clear()
        return count

    stale = [key for key in memo if key.startswith(prefix)]
    for key in stale:
        del memo[key]
    return len(stale)
