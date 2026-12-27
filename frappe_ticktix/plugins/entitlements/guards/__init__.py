"""
The gates: where a plan actually stops something.

Layered, because no single Frappe hook can do the job. Checked against Frappe 16.56:

* the ``has_permission`` hook only fires when a document is in hand, so it cannot block a
  list view or a new document;
* ``Administrator`` short-circuits the permission system entirely.

Administrator stays with Ticktix (D21, D62) but is gated by the plan like anyone else
(PO-4): only verified Ticktix staff pass (:func:`checks.is_staff`). The client's own admin is
a Company Admin with every other role. So the two gates that have to hold against a
determined client administrator are the ones that do not go through the permission system
at all:

====  =====================  ==============================================================
#     module                 what it really stops
====  =====================  ==============================================================
2     :mod:`request`         the doctype or method in the request: REST, desk data calls,
                             the SPAs, reports, search. Holds with any role, Administrator included.
3     :mod:`docs`            every write, whatever its route: desk, import, API, scheduled
                             job, server-side code, ``ignore_permissions``. Scheduled jobs
                             run as Administrator and are still gated (BR-16).
4     :mod:`docs`            opening or printing one gated or frozen document.
5     :mod:`docs`            lists, reports, search and link fields come back empty.
6     :mod:`frontend`        hiding and upgrade hints. Never the lock.
7     :mod:`settings`        a client flipping a setting the plan owns (BR-15.2).
====  =====================  ==============================================================

:mod:`fields` sits across layers 3 and 6: where a feature lives inside a shared form, only
that part is withheld, so Starter can still check in from the phone but no location is
stored (BR-5.2).

The whole budget is 20 ms per request (§11), so the hot path is: read the plan from Redis,
look the doctype up in a dict built at import, return.

Technical notes §5.
"""
