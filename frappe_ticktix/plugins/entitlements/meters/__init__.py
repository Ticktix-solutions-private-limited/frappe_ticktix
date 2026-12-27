"""
Counting what each client uses, the same way every time, so an invoice can be defended line
by line (BR-3).

Each meter has one written definition, which lives in the registry and reads the same in the
system, on the client's usage page, on the invoice and in the contract.

Three things happen here:

* :mod:`counters` answers "how many right now", which is what a capacity cap needs.
* :mod:`snapshot` writes a reading every day, which is what the monthly bases are worked out
  from. A monthly figure is never a single month-end look (BR-3.1).
* :mod:`events` records the moment a seat is switched on or off, because the peak number of
  agents or CRM users active *at the same moment* cannot be recovered from daily readings
  (D5, D4).
* :mod:`reporter` posts the readings to our ERP weekly and at month end.
"""

from __future__ import annotations



def count_now(key: str, company: str | None = None) -> float:
    """The figure a cap compares with (WP3 §7.1). Unknown key: KeyError."""
    from frappe_ticktix.plugins.entitlements.meters import common, counters

    if key not in common.METER_KEYS:
        raise KeyError(key)
    return counters.count(key, company=company)


def month_value(key: str, company: str | None = None, month=None) -> float:
    from frappe_ticktix.plugins.entitlements.meters import snapshot

    return snapshot.month_value(key, company, month)


def status(key: str, company: str | None = None):
    from frappe_ticktix.plugins.entitlements.meters import thresholds

    return thresholds.status(key, company, with_month=True)


def notices() -> list[dict]:
    from frappe_ticktix.plugins.entitlements.meters import thresholds

    return thresholds.notices()


def peak(key: str, start, end):
    from frappe_ticktix.plugins.entitlements.meters import seats

    return seats.peak(key, start, end)
