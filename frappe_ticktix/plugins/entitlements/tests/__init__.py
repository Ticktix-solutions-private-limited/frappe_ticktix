"""
Tests for the entitlement system.

Two kinds, both named in the requirements as the acceptance criteria:

* :mod:`test_scenarios` works through the worked scenarios of BRD §10, which are written as
  acceptance tests on purpose: the free HR client who grows, the seasonal helpdesk, the
  leaver, the asset band crossed mid-year, the downgrade, the unpaid lifecycle, the back
  doors, and the tamper attempt.
* :mod:`test_channels` works through the BR-16 channel list: the desk, the mobile app, the
  portals, web forms, imports, the API and scheduled jobs. Every new feature restriction is
  supposed to be accepted against this list, and every upgrade is supposed to re-run it.

:mod:`helpers` puts a plan in force without needing our ERP, so a test can say "this client
is on HR Professional with no CRM" in one line.
"""
