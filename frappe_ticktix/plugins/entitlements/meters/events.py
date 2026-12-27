"""
The first version's seat-event module, kept as names only. Seats now live in :mod:`seats`
(WP3 §6): events are written by comparing each user's seat with their last event, and the
peak is worked out by replaying them.
"""

from __future__ import annotations

from frappe_ticktix.plugins.entitlements.meters import seats

SEAT_EVENT = seats.SEAT_EVENT


def backfill_opening_totals() -> None:
    """When entitlements are switched on: open a seat event for everyone who holds one."""
    seats.after_migrate()


def peak_in_month(meter_key: str, month_start: str) -> int:
    from frappe_ticktix.plugins.entitlements.meters import common

    return seats.peak(meter_key, *common.month_bounds(month_start))[0]


on_user_change = seats.user_changed
on_hd_agent_change = seats.agent_changed
on_hd_agent_insert = seats.agent_changed
on_hd_agent_trash = seats.agent_changed
