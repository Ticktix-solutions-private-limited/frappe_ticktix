"""
The feature-key registry: the single source of truth for what a plan can switch on or off.

Every restriction in the system names a key from this file. Keys are named for what they do
("payroll.core", "hr.gps_checkin"), never for a plan ("professional"), so repackaging a plan is
a data change in ``ticktix_control`` and never touches code (BR-1.4, BRL-11).

This registry says **what code a key covers**. It never says which plan has it: that lives in
``ticktix_control``, which syncs ``Ticktix Feature`` records from here at migrate so a key
unknown to this file cannot be put on a plan (TN §7.2).

**A key that is not in a site's plan is off** (BRL-14). That covers features we have placed and
chosen not to sell, and it covers anything new that arrives in a Frappe, ERPNext, HRMS,
Helpdesk or CRM upgrade, because a new doctype belongs to no key until someone places it.
:func:`unplaced_doctypes` is the upgrade check that finds those.

Technical notes §4.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

# --------------------------------------------------------------------------------------
# Products and meters
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Product:
    code: str
    label: str
    meter: str
    #: how the month's billable figure is derived from the daily readings
    basis: str  # any_day | peak | current | per_month


PRODUCTS: tuple[Product, ...] = (
    Product("hr", "HR and Payroll", "hr.employees", "any_day"),
    Product("asset", "Asset Management", "asset.count", "peak"),
    Product("helpdesk", "Helpdesk", "helpdesk.agents", "peak"),
    Product("crm", "CRM", "crm.users", "peak"),
    Product("erp", "ERP", "erp.users", "peak"),
    Product("mfg", "Manufacturing", "erp.users", "peak"),
)

PRODUCTS_BY_CODE: dict[str, Product] = {p.code: p for p in PRODUCTS}


@dataclass(frozen=True)
class Meter:
    key: str
    product: str
    label: str
    basis: str
    #: the one written definition, which must read the same in the system, on the client's
    #: usage page, on the invoice and in the contract (BR-3)
    definition: str
    #: counted per company as well as in total, for multi-company quotes (BR-3.2)
    per_company: bool = False


METERS: tuple[Meter, ...] = (
    Meter(
        "hr.employees",
        "hr",
        "Active employees",
        "any_day",
        "Employee records with status Active or Suspended on any day of the billing month, and "
        "employees who left up to and including their relieving date. Contractors and interns "
        "with an Employee record count. Inactive employees never count.",
        per_company=True,
    ),
    Meter(
        "payroll.processed_employees",
        "hr",
        "Payroll-processed employees",
        "per_month",
        "Employees with a submitted salary slip whose pay period ends in the month. Draft and "
        "cancelled slips do not count.",
        per_company=True,
    ),
    Meter(
        "asset.count",
        "asset",
        "Assets in service",
        "peak",
        "Every Asset record that still exists, one per record whatever its quantity, including "
        "Draft, Work In Progress and Fully Depreciated. Sold, Scrapped, Capitalized and "
        "Cancelled assets do not count, nor do consumables and spares held as stock.",
        per_company=True,
    ),
    Meter(
        "helpdesk.agents",
        "helpdesk",
        "Helpdesk agents",
        "peak_concurrent",
        "The highest number of agents active at the same moment in the month. An agent is an "
        "HD Agent marked active, or an enabled user with the Agent or Agent Manager role and no "
        "HD Agent record. Portal customers, people mentioned on tickets, report readers and "
        "Ticktix support never count. Swapping one person for another costs nothing.",
    ),
    Meter(
        "crm.users",
        "crm",
        "CRM users",
        "peak_concurrent",
        "The highest number of enabled users holding the CRM Agent role at the same moment in "
        "the month. CRM Viewer is free. ERP users with only Sales User or Sales Manager, "
        "System Managers without CRM Agent, and Ticktix support never count.",
    ),
    Meter(
        "erp.users",
        "erp",
        "ERP desk users",
        "peak_concurrent",
        "The highest number of enabled desk users with access to any ERP module at the same "
        "moment in the month. People using only the mobile app or employee self-service do not "
        "count, nor does Ticktix support.",
    ),
    Meter(
        "platform.companies",
        "erp",
        "Companies",
        "current",
        "Legal entities set up on the site. Every Company record counts, whether or not it "
        "is transacting. Branches and client sites are not companies and do not count.",
    ),
    Meter(
        "helpdesk.tickets",
        "helpdesk",
        "Tickets raised",
        "per_month",
        "Tickets created in the month, whatever their state.",
    ),
    Meter(
        "crm.leads",
        "crm",
        "Leads created",
        "per_month",
        "CRM leads created in the month, whatever their state.",
    ),
    Meter(
        "platform.storage_gb",
        "hr",
        "Storage used",
        "current",
        "Files held in Ticktix storage, in gigabytes of 1,024³ bytes, each stored file counted "
        "once. The database and backups do not count (D38).",
    ),
    Meter(
        "email.outgoing",
        "hr",
        "Outgoing email",
        "per_month",
        "Email sent in the month through a Ticktix-paid mail service, excluding sign-in, "
        "password-reset and one-time-code email. A site using the client's own mail account "
        "has no email meter.",
    ),
)

METERS_BY_KEY: dict[str, Meter] = {m.key: m for m in METERS}


# --------------------------------------------------------------------------------------
# Limits
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Limit:
    key: str
    label: str
    unit: str
    #: the behaviour used when the plan does not state one. The plan always wins: the BR-6
    #: table is a default held in ``ticktix_control``, not an ``if`` in a guard (BR-6).
    default_behaviour: str = "hard"
    definition: str = ""


LIMITS: tuple[Limit, ...] = (
    Limit(
        "platform.storage_gb",
        "File storage",
        "GB",
        "hard",
        "Warn the administrator at 80%. Refuse new uploads at 100%. Nothing is ever deleted "
        "and ops can raise the ceiling.",
    ),
    Limit(
        "hr.geo_points_per_day",
        "Location points per employee per day",
        "points",
        "hard",
        "Set by the plan, not by the client. Points beyond the limit are not stored.",
    ),
    Limit(
        "hr.geo_raw_retention_days",
        "Location history kept",
        "days",
        "unlimited",
        "Raw location points are deleted after this many days. Daily travel summaries are "
        "kept for the whole subscription.",
    ),
    # In milliseconds, to match the field on Location Tracking Settings exactly. The default
    # is 30 s stationary and 5 s travelling (D6); naming the unit here avoids a conversion
    # between the plan and the setting, which is the easiest place to get this wrong.
    Limit(
        "hr.geo_interval_balanced_ms",
        "Location interval, stationary",
        "milliseconds",
        "unlimited",
        "How often the app reports a location while the person is not travelling. Set by the "
        "plan, not by the client.",
    ),
    Limit(
        "hr.geo_interval_travelling_ms",
        "Location interval, travelling",
        "milliseconds",
        "unlimited",
        "How often the app reports a location while the person is travelling. Set by the "
        "plan, not by the client.",
    ),
    Limit(
        "platform.api_calls_per_hour",
        "API calls per hour",
        "calls",
        "hard",
        "Fair use for the client's own systems (D37). Counted per site per clock hour; over it "
        "their API calls get HTTP 429 while the desk, portals and the mobile app carry on.",
    ),
    Limit(
        "custom.doctypes",
        "Custom forms",
        "forms",
        "hard",
        "How many custom DocTypes the client may create. Ten on paid plans, more by contract.",
    ),
    Limit(
        "helpdesk.tickets_per_month",
        "Tickets a month",
        "tickets",
        "soft",
        "On a free plan this warns the administrator and alerts sales. It never blocks a ticket.",
    ),
    Limit(
        "crm.leads_per_month",
        "Leads a month",
        "leads",
        "soft",
        "On a free plan this warns the administrator and alerts sales. It never blocks a lead.",
    ),
    Limit(
        "email.outgoing_per_month",
        "Outgoing email a month",
        "messages",
        "unlimited",
        "Only applies to a site on a Ticktix-paid mail service. Sign-in, password-reset and "
        "one-time-code email always goes out.",
    ),
    Limit(
        "platform.api_calls_per_day",
        "API calls a day",
        "calls",
        "unlimited",
        "Fair use. Slows or stops only the API, never the desk or the mobile app.",
    ),
)

LIMITS_BY_KEY: dict[str, Limit] = {lim.key: lim for lim in LIMITS}


# --------------------------------------------------------------------------------------
# Features
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Feature:
    """One thing a plan can switch on or off, and the code it covers."""

    key: str
    product: str
    label: str
    description: str = ""

    #: doctypes gated entirely by this key
    doctypes: tuple[str, ...] = ()
    #: doctypes this key gates for **writing** only; reading one is open to every plan.
    #:
    #: For the definitions the desk reads in order to draw a page the client is entitled to.
    #: A workspace with a chart on it loads that chart's ``Dashboard Chart`` record through
    #: ``form.load.getdoc`` before it can draw anything, so gating the read put "not
    #: permitted" over **Shift & Attendance** for an HR Starter client whose own attendance
    #: figures the chart was showing.
    #:
    #: The distinction is the honest one. What ``custom.configure`` sells is *building* a
    #: chart or a card, and the write guard still refuses that. Reading the definition of a
    #: standard chart that shipped with HRMS, over data the plan includes, is not a feature
    #: anyone buys. The tile itself is decided separately, by the doctype the chart reads
    #: (``_tile_state``), so a chart over something the plan does not carry is still taken
    #: off the page.
    #:
    #: Navigation is unaffected: :func:`keys_for_navigation` folds these back in, so
    #: ``Dashboard Chart`` stays off a client admin's Build sidebar.
    authoring_only: tuple[str, ...] = ()
    #: whole app modules gated by this key, as ``(app_module_name,)``. Gating a module covers
    #: every doctype in it, including ones a future upgrade adds, which is what BRL-14 asks for.
    modules: tuple[str, ...] = ()
    #: dotted paths of whitelisted methods gated by this key. A trailing ``.*`` covers every
    #: method under that path (WP2 §3.2), so a new endpoint upstream adds is gated already.
    methods: tuple[str, ...] = ()
    #: some records of a doctype, not all of it, as ``"Doctype[field=value,...]"``. ``!=``,
    #: ``in`` and ``not in`` (values split by ``|``) are allowed. ``"Doctype!write"``: every
    #: record may be read under the doctype's own key, only changing one needs this key. Used where one doctype holds
    #: records of several products: an Assignment Rule on HD Ticket is Helpdesk's, one on
    #: CRM Lead is CRM's (WP2 §3.1). Read by ``guards.records``.
    records: tuple[str, ...] = ()
    #: desk pages gated by this key
    pages: tuple[str, ...] = ()
    #: reports gated by this key **by name**. Only needed where a report does not follow the
    #: doctype it reads: a report normally inherits its placement from its ``ref_doctype``,
    #: which is where its data lives and is right nearly everywhere. ``Audit System Hooks``
    #: is the case that is not -- §3.5 keeps it to Ticktix staff, but it reports on
    #: ``Property Setter``, which is Configure on every plan, so following the doctype would
    #: have handed it to every client.
    reports: tuple[str, ...] = ()
    #: workspaces gated by this key
    workspaces: tuple[str, ...] = ()
    #: HRMS mobile app (PWA) view names gated by this key
    pwa_views: tuple[str, ...] = ()
    #: single-doctype settings the plan owns, as ``(doctype, fieldname, value_when_off)``. The
    #: settings guard forces these back whenever the client changes them (BR-15.2).
    settings: tuple[tuple[str, str, Any], ...] = ()
    #: settings whose value the plan owns even while the feature is on, as
    #: ``(doctype, fieldname, limit_key)``. Used where the plan, not the client, decides how
    #: much of something is allowed: the location reporting frequency and the maximum points
    #: a day are set by the plan and override whatever the client has typed (D6).
    settings_from_limit: tuple[tuple[str, str, str], ...] = ()
    #: fields stripped before insert when the key is off, as ``(doctype, fieldname)``. Used
    #: where a feature lives inside a shared form, so only that part is withheld (BR-5.2).
    fields: tuple[tuple[str, str], ...] = ()
    #: user types this key grants
    user_types: tuple[str, ...] = ()
    #: roles this key grants. A role alone never grants anything: the key decides.
    roles: tuple[str, ...] = ()

    #: on every plan and in every state, never gated, not even on a lapsed account (BRL-9)
    always_on: bool = False
    #: the client's daily operations. Never blocked by a limit or a billing state for a paying
    #: client (BRL-6), though a feature the plan does not include is still unavailable.
    never_blocked: bool = False
    #: available to Ticktix staff only, never to a client user
    staff_only: bool = False
    #: needs ``hosting: dedicated`` whatever the contract says (D15)
    requires_dedicated: bool = False
    #: another key that must also be on for this one to resolve
    requires_feature: str | None = None
    #: the app that must be installed for this key to mean anything. Absent app, the key
    #: simply has nothing to gate, and nothing here imports it.
    requires_app: str | None = None
    #: the feature is not built yet. Its key exists so it gates correctly the day it ships,
    #: and so nothing claims it is available (D8).
    build_pending: bool = False
    #: holds sensitive personal data, so it is off unless a contract names it (D18)
    sensitive: bool = False
    #: no published plan carries this key: it is closed for every client, and only a contract
    #: or an Enterprise override can name it (D9, D18). It changes what a client is told when
    #: they meet it — M2's "it is part of {higher_plan}" would be a promise we cannot keep,
    #: and would send an administrator off to buy a plan that still would not include it.
    not_published: bool = False
    #: the product we do sell in its place, named in that message so the client is given
    #: somewhere to go rather than just a refusal. Our own product label, never an upstream
    #: app's name.
    instead: str | None = None


# ---------------------------------------------------------------- platform (§4.7, §7.9)

_PLATFORM: tuple[Feature, ...] = (
    Feature(
        "platform.sso",
        "platform",
        "Single sign-on",
        "Sign-in through the Ticktix identity provider.",
        methods=(
            "frappe_ticktix.api.ticktix_login",
            "frappe_ticktix.api.ticktix_logout",
            "frappe_ticktix.plugins.authentication.login_callback.custom_oauth_handler",
            "frappe_ticktix.plugins.authentication.oauth_provider.get_social_login_providers",
        ),
        always_on=True,
    ),
    Feature(
        "platform.mobile_app",
        "platform",
        "Mobile app",
        "The Android app and the browser app, and the token sign-in they use.",
        doctypes=("PWA Notification",),
        methods=(
            "frappe_ticktix.api.mobile_login",
            "frappe_ticktix.api.mobile_logout",
            "frappe_ticktix.plugins.authentication.user_mapper.get_jwt_user_info",
            "frappe_ticktix.plugins.authentication.user_mapper.sync_jwt_user_data",
            "frappe_ticktix.api.v1.jwt_api.get_user_profile",
            "frappe_ticktix.api.v1.jwt_api.mobile_api_info",
            "frappe_ticktix.api.v1.jwt_api.test_jwt_auth",
            # Infrastructure, not a product feature: our own monitoring calls it, and it
            # must answer on a suspended site too.
            "frappe_ticktix.api.v1.jwt_api.health_check",
        ),
        always_on=True,
    ),
    Feature(
        "platform.data_export",
        "platform",
        "Data export",
        "A full export of the client's own data, whenever they ask, with no exit fee.",
        always_on=True,
    ),
    Feature(
        "platform.storage",
        "platform",
        "File storage",
        "Attachments, documents and photos held in Ticktix storage, under the plan's ceiling.",
        always_on=True,
    ),
    Feature(
        "platform.branding_basic",
        "platform",
        "Company logo and help menu",
        "The client's own logo in the desk, and the help menu.",
        methods=("frappe_ticktix.plugins.branding.logo_manager.get_company_logo",),
        always_on=True,
    ),
    Feature(
        "platform.custom_branding",
        "platform",
        "White labelling",
        "The app title, favicon and sign-in page carry the client's brand.",
        doctypes=("Website Settings",),
    ),
    Feature(
        "platform.integrations",
        "platform",
        "API keys, OAuth clients and webhooks",
        "Programmatic access from the client's own systems.",
        doctypes=("OAuth Client", "Webhook", "Webhook Request Log"),
        methods=(
            "frappe.core.doctype.user.user.generate_keys",
            "frappe.integrations.doctype.webhook.webhook.get_webhook_data",
            "frappe.integrations.oauth2.register_client",
        ),
        # Outgoing webhooks are run by Frappe after every save, which no gate reaches, so on
        # a plan without integrations each one is switched off (WP2 §10).
        settings=(("Webhook", "enabled", 0),),
    ),
    Feature(
        "platform.ai_assistant",
        "platform",
        "AI assistant and agents",
        "Frappe Flow in full: assistant, agents, knowledge bases, web search and triggers. "
        "Enterprise only, on the client's own AI key. We never supply a key, so the set-up "
        "screens are gated too (D10).",
        modules=("Flow",),
        doctypes=("Flow Provider", "Flow Model", "Flow Settings"),
        fields=(("Studio Settings", "ai_api_key"),),
    ),
    Feature(
        "platform.demo_data",
        "platform",
        "Demo data packs",
        "Loading and clearing demo records. For Ticktix staff running demos and trials.",
        doctypes=("TickTix Demo Data", "TickTix Demo Record"),
        methods=(
            "frappe_ticktix.demo.api.get_status",
            "frappe_ticktix.demo.api.load_demo_data",
            "frappe_ticktix.demo.api.clear_demo_data",
            "frappe_ticktix.demo.api.check_clear",
        ),
        staff_only=True,
    ),
    Feature(
        "platform.staff_approval",
        "platform",
        "Approval before Ticktix support signs in",
        "The client approves each Ticktix staff sign-in before it happens, like Customer "
        "Lockbox. Enterprise, by contract only (D21, TN §2.2). It gates no screen: the staff "
        "sign-in reads it (WP1 §7.3).",
    ),
    Feature(
        "platform.developer_tools",
        "platform",
        "Developer tools",
        "Recorder, package export and import, developer mode.",
        doctypes=("Recorder", "Package", "Package Import", "Package Release"),
        # The Recorder is a doctype in v16, with its start, stop and export in frappe.recorder
        # (C-3).
        methods=(
            "frappe.recorder.*",
            "frappe.core.doctype.recorder.recorder.add_indexes",
            "frappe.core.doctype.recorder.recorder.optimize",
            "frappe_ticktix.plugins.authentication.jwt_validator.test_jwt_config",
            "frappe_ticktix.plugins.authentication.jwt_validator.clear_jwks_cache",
            "frappe_ticktix.tests.diagnostics.session_check.check_session_state",
        ),
        staff_only=True,
    ),
    Feature(
        "platform.navigation_setup",
        "platform",
        "The shape of the desk",
        "The desktop icons, the navbar and the other screens that decide what a site's menus "
        "look like. Ours, not a client's: a client who can edit a Desktop Icon can put back "
        "what their plan took off the menu, and one who can edit Navbar Settings can take our "
        "branding off (navigation document §3.5).",
        doctypes=(
            "Desktop Icon",
            "Desktop Settings",
            "Navbar Settings",
            "Navbar Item",
            "Page",
            "Module Def",
            "Module Onboarding",
            "Global Search Settings",
        ),
        staff_only=True,
    ),
    Feature(
        "platform.sign_in_setup",
        "platform",
        "Sign-in settings",
        "Where sign-in points and what it trusts. Sign-in belongs to this app and to our "
        "identity provider, and single sign-on is on for every client in every state "
        "(BRL-9), so a client changing these could lock themselves out of a site we are "
        "responsible for (navigation document §3.5).",
        doctypes=(
            "Social Login Key",
            "LDAP Settings",
            "OAuth Provider Settings",
            "Push Notification Settings",
        ),
        staff_only=True,
    ),
    Feature(
        "platform.analytics_sync",
        "platform",
        "Analytics sync",
        "DuckDB Sync, new in Frappe v16. Off until it has been placed in a plan, which is what "
        "BRL-14 asks for of anything an upstream release adds: a new feature starts off rather "
        "than quietly becoming free for everyone (navigation document §3.5).",
        doctypes=("DuckDB Sync",),
        staff_only=True,
        build_pending=True,
    ),
    Feature(
        "platform.running_the_site",
        "platform",
        "How the site is running",
        "The logs and job queues a site keeps about itself: errors, background work, who "
        "viewed what, which patches ran. Ours, because running the site is our job, and "
        "because a client reading a raw Error Log reads our internals and tracebacks from "
        "other clients' integrations. What the client is owed about their own site -- "
        "storage used, how much of the plan is spent -- is on Plan and Usage instead "
        "(navigation document §3.5, System row).",
        doctypes=(
            "Error Log",
            "API Request Log",
            "View Log",
            "Patch Log",
            "Scheduled Job Type",
            "Scheduled Job Log",
            "RQ Job",
            "RQ Worker",
            "Background Task",
            "Submission Queue",
            "Automation Trigger Queue",
            "System Health Report",
        ),
        #: Placed by name because neither follows the doctype it reads. ``Audit System
        #: Hooks`` reports on ``Property Setter``, which is Configure on every plan, and
        #: ``Database Storage Usage By Tables`` on ``Error Log``, which is in this feature
        #: already -- but only because the log happens to be ours too, and a report should
        #: not depend on that coincidence to stay closed.
        reports=(
            "Audit System Hooks",
            "Database Storage Usage By Tables",
        ),
        staff_only=True,
    ),
)

# ---------------------------------------------------------------- customisation (§7.8, D15)

_CUSTOM: tuple[Feature, ...] = (
    Feature(
        "custom.configure",
        "custom",
        "Configuring forms and reports",
        "Custom fields, form customisation, print formats, letter heads, report builder, "
        "dashboards, number cards, notifications, email templates, web forms and data import.",
        doctypes=(
            "Custom Field",
            "Customize Form",
            "Property Setter",
            "Print Format",
            "Letter Head",
            "Dashboard",
            "Notification",
            "Email Template",
            "Web Form",
            "Data Import",
        ),
        #: Building one is Configure; the desk reading one in order to draw a workspace tile
        #: is not. See ``Feature.authoring_only``.
        authoring_only=("Dashboard Chart", "Number Card"),
    ),
    Feature(
        "custom.build",
        "custom",
        "Workflows and custom forms",
        "Workflows, auto email reports, custom DocTypes up to the plan's limit, and SQL "
        "query reports.",
        doctypes=("Workflow", "Workflow State", "Workflow Action Master", "Auto Email Report"),
        records=(
            "Assignment Rule[document_type not in HD Ticket|CRM Lead|CRM Deal]",
            "Report[report_type=Query Report,is_standard=No]",
            "DocType[custom=1]",
        ),
    ),
    Feature(
        "custom.browser_scripts",
        "custom",
        "Scripts in the browser",
        "Client scripts, helpdesk and CRM form scripts, the Studio app builder, and a "
        "client website (web pages, themes and website scripts).",
        doctypes=(
            "Client Script",
            # A client website is Enterprise (navigation doc §3.5, PO-11, 14 Dec 2026). Pages
            # already published still render for visitors: only editing is gated. Website
            # Settings is also under platform.custom_branding (app title, favicon, sign-in
            # page, Enterprise), so either key opens it.
            "Web Page",
            "Website Theme",
            "Website Script",
            "Website Settings",
            "Studio App",
            "Studio Page",
            "Studio Settings",
            "HD Form Script",
            "CRM Form Script",
        ),
        modules=("Studio",),
    ),
    Feature(
        "custom.automation",
        "custom",
        "Automation flows",
        "The Frappe automation engine: waits, branches, template email, HTTP calls, and CRM "
        "workflow automations.",
        modules=("Automation Engine",),
        doctypes=("Automation Flow", "Automation Flow Action", "Automation Flow Log"),
    ),
    Feature(
        "custom.server_code",
        "custom",
        "Code on the server",
        "Server scripts, the system console, script reports and server-script automation "
        "actions. Needs dedicated hosting, because the switch that allows them is bench-wide.",
        doctypes=("Server Script", "System Console"),
        records=("Report[report_type=Script Report,is_standard=No]",),
        methods=(
            "frappe.desk.doctype.system_console.system_console.execute_code",
            "frappe.desk.doctype.system_console.system_console.show_processlist",
        ),
        requires_dedicated=True,
    ),
)

# ---------------------------------------------------------------- HR and payroll (§4.1)

_HR: tuple[Feature, ...] = (
    Feature(
        "hr.core",
        "hr",
        "Employee records, leave and attendance",
        "Employee records and documents, leave, attendance, check-in and the organisation chart.",
        doctypes=(
            # employee and the structures around them
            "Employee",
            "Employee Grade",
            "Employee Skill Map",
            "Employment Type",
            "Department",
            "Designation",
            "Branch",
            "Identification Document Type",
            "Employee Document Type",
            # leave
            "Leave Application",
            "Leave Allocation",
            "Leave Type",
            "Leave Period",
            "Leave Policy",
            "Leave Policy Assignment",
            "Leave Block List",
            "Leave Control Panel",
            "Leave Ledger Entry",
            "Leave Adjustment",
            "Compensatory Leave Request",
            "Earned Leave Schedule",
            "Holiday List",
            "Holiday List Assignment",
            # attendance and check-in
            "Attendance",
            "Attendance Request",
            "Employee Checkin",
            "Employee Attendance Tool",
            # the daily digest of what staff did, and the masters the Employee form links to
            "Daily Work Summary",
            "Daily Work Summary Group",
            "Employee Health Insurance",
            # The settings single stays reachable, because a client's System Manager has
            # plenty of legitimate settings here. The fields the plan owns are forced back
            # by the settings guard instead (BR-15.2).
            "HR Settings",
            # ours
            "States",
            "Division",
            "Branch Location",
            "Family Details",
            "Document",
        ),
        pages=("organizational-chart",),
        methods=(
            "frappe_ticktix.plugins.hr.checkin.checkin_manager.create_checkin",
            "frappe_ticktix.plugins.hr.checkin.checkin_manager.get_current_shift_for_employee",
            "frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_attendance",
            "frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_bulk_attendance",
            "frappe_ticktix.plugins.hr.attendance.attendance_manager.get_attendance_summary",
            "frappe_ticktix.plugins.hr.attendance.attendance_status_override.get_status_options_for_client",
        ),
        never_blocked=True,
    ),
    Feature(
        "hr.self_service",
        "hr",
        "Employee self-service",
        "Staff sign in to see their own records, apply for leave and check in.",
        user_types=("Employee Self Service",),
        # An employee's own request to change their salary bank account (PO-7, 14 Dec 2026)
        doctypes=("Bank Details Change Request",),
    ),
    Feature(
        "hr.lifecycle",
        "hr",
        "Joining, moving and leaving",
        "Onboarding, transfers, promotions, exit, full and final settlement, and grievances.",
        doctypes=(
            "Employee Onboarding",
            "Employee Onboarding Template",
            "Employee Boarding Activity",
            "Employee Separation",
            "Employee Separation Template",
            "Employee Promotion",
            "Employee Transfer",
            "Employee Property History",
            "Exit Interview",
            "Full and Final Statement",
            "Employee Grievance",
            "Grievance Type",
        ),
    ),
    Feature(
        "payroll.core",
        "hr",
        "Payroll",
        "Salary structures, payslips, arrears, loans, reimbursements, gratuity, benefits and "
        "leave encashment.",
        modules=("Payroll",),
        # These sit in the HR module, not Payroll, so the module gate above does not reach
        # them. Both are Professional features (§7.7).
        doctypes=("Employee Advance", "Leave Encashment"),
        pwa_views=("salary-slip", "salary-slips", "employee-advance", "employee-advances"),
        never_blocked=True,
    ),
    Feature(
        "payroll.statutory",
        "hr",
        "Statutory payroll and filing",
        "Provident fund and ECR, ESI, professional tax, labour welfare fund, income tax and "
        "the quarterly and annual returns.",
        doctypes=(
            "Income Tax Slab",
            "Employee Tax Exemption Category",
            "Employee Tax Exemption Sub Category",
            "Employee Tax Exemption Declaration",
            "Employee Tax Exemption Proof Submission",
            "Form 16",
            "India Payroll Company Setting",
            "TDS Challan",
            "TDS Return",
        ),
        modules=("India Payroll",),
        requires_app="india_payroll",
        requires_feature="payroll.core",
        # The deductions themselves are worked out inside HRMS's salary slip (india_payroll's
        # regional overrides), which no doctype gate reaches. These are the app's own master
        # switches (``company_settings.is_statutory_enabled``), so off means off (C-1).
        settings=(
            ("Payroll Settings", "enable_epf", 0),
            ("Payroll Settings", "enable_esic", 0),
            ("Payroll Settings", "enable_professional_tax", 0),
            ("Payroll Settings", "enable_lwf", 0),
            ("Payroll Settings", "enable_tds_filing", 0),
        ),
        reports=(
            "Bank Mandate Report",
            "Employee Provident Fund Register",
            "ESIC Register",
            "LWF Register",
        ),
        pages=("tax-regime-selector",),
        methods=(
            "india_payroll.india_payroll.page.tax_regime_selector.tax_regime_selector.*",
            "india_payroll.india_payroll.report.employee_provident_fund_register.employee_provident_fund_register.get_ecr_file",
            "india_payroll.india_payroll.tds.*",
        ),
        never_blocked=True,
    ),
    Feature(
        "hr.recruitment",
        "hr",
        "Recruitment",
        "Requisitions, staffing plans, openings, applicants, interviews, offers and referrals.",
        doctypes=(
            "Job Requisition",
            "Staffing Plan",
            "Job Opening",
            "Job Opening Template",
            "Job Applicant",
            "Job Applicant Source",
            "Interview",
            "Interview Type",
            "Interview Feedback",
            "Interviewer",
            "Job Offer",
            "Job Offer Term",
            "Job Offer Term Template",
            "Offer Term",
            "Interest",
            "Appointment Letter",
            "Appointment Letter Template",
            "Employee Referral",
            "Skill",
            "Skill Assessment",
            "Designation Skill",
            "Candidate",
        ),
    ),
    Feature(
        "hr.performance",
        "hr",
        "Performance",
        "Appraisal cycles, goals, key result areas and performance feedback.",
        doctypes=(
            "Appraisal",
            "Appraisal Cycle",
            "Appraisal Template",
            "Goal",
            "KRA",
            "Employee Performance Feedback",
            "Employee Feedback Criteria",
        ),
    ),
    Feature(
        "hr.expenses",
        "hr",
        "Expense claims and travel",
        "Expense claims, travel requests and multi-currency expenses.",
        doctypes=(
            "Expense Claim",
            "Expense Claim Type",
            "Travel Request",
            "Travel Itinerary",
            "Purpose of Travel",
        ),
        settings=(("HR Settings", "enable_multi_currency_expense_claim", 0),),
        pwa_views=("expense-claim", "expense-claims"),
    ),
    Feature(
        "hr.gps_checkin",
        "hr",
        "Location on check-in",
        "A check-in records where it was made, and a shift can be fenced to a location. "
        "Below this plan, staff can still check in from the phone: no location is stored.",
        doctypes=("Shift Location",),
        fields=(("Employee Checkin", "latitude"), ("Employee Checkin", "longitude")),
        settings=(("HR Settings", "allow_geolocation_tracking", 0),),
    ),
    Feature(
        "hr.live_tracking",
        "hr",
        "Live location tracking",
        "Where a person is during their shift, and the daily travel summary from it. The plan "
        "sets whether tracking is on, how often a location is reported, and how many points a "
        "day are kept. The client still chooses who is tracked, per shift assignment.",
        doctypes=(
            "Live GEO Tracking",
            "Daily Travel Summary",
            "Geo Tracking Settings",
            "Location Tracking Settings",
        ),
        pages=("live-geo-tracking-map",),
        fields=(("Shift Assignment", "custom_enable_live_geo_tracking"),),
        # Switched off entirely below Workforce, whatever the client has set.
        settings=(("Location Tracking Settings", "enabled", 0),),
        # On Workforce, the plan still owns how often a location is reported and how many
        # points a day are kept. The client chooses who is tracked, not how hard (D6).
        settings_from_limit=(
            ("Geo Tracking Settings", "max_points_per_employee_day", "hr.geo_points_per_day"),
            (
                "Location Tracking Settings",
                "balanced_time_interval_ms",
                "hr.geo_interval_balanced_ms",
            ),
            (
                "Location Tracking Settings",
                "high_time_interval_ms",
                "hr.geo_interval_travelling_ms",
            ),
        ),
        methods=(
            "frappe_ticktix.api.geo_tracking.get_employee_travel_summary",
            "frappe_ticktix.api.geo_tracking.get_team_travel_summary",
            "frappe_ticktix.api.geo_tracking.reprocess_travel_summary",
            "frappe_ticktix.api.geo_tracking.trigger_batch_processing",
        ),
    ),
    Feature(
        "hr.shift_roster",
        "hr",
        "Shifts and rosters",
        "Shift types, assignments, schedules and shift requests.",
        doctypes=(
            "Shift Type",
            "Shift Assignment",
            "Shift Assignment Tool",
            "Shift Schedule",
            "Shift Schedule Assignment",
            "Shift Request",
        ),
        pwa_views=("shift-request", "shift-requests", "shift-assignment"),
    ),
    Feature(
        "hr.biometric",
        "hr",
        "Biometric device sync",
        "Attendance marked automatically from check-ins pushed by a biometric device.",
        settings=(("Shift Type", "enable_auto_attendance", 0),),
        requires_feature="hr.shift_roster",
    ),
    Feature(
        "hr.overtime",
        "hr",
        "Overtime",
        "Overtime types, slips and their salary components.",
        doctypes=("Overtime Type", "Overtime Slip", "Overtime Salary Component"),
    ),
    Feature(
        "hr.client_site_posting",
        "hr",
        "Staff posted to client sites",
        "Which of the client's own customers a person is posted to, and on which shift. "
        "Built as Work Site on Shift Assignment (D39, WP7). Not CustomerEmployee, which is "
        "canteen ordering's (PO-6).",
        # Work Site is open when any of its three keys is on (WP7 §3.4)
        doctypes=("Work Site",),
    ),
    Feature(
        "hr.timesheets",
        "hr",
        "Timesheets and project profitability",
        "Timesheet-based salary and the project profitability report. Needs ERP Projects.",
        doctypes=("Timesheet",),
        requires_feature="erp.projects",
    ),
    Feature(
        "hr.training",
        "hr",
        "Training",
        "Training events, programmes, feedback and results. Not sold on any published plan.",
        doctypes=(
            "Training Event",
            "Training Program",
            "Training Feedback",
            "Training Result",
            "Employee Training",
        ),
    ),
    Feature(
        "hr.vehicle",
        "hr",
        "Vehicles",
        "Vehicle log and servicing. Not sold on any published plan.",
        doctypes=("Vehicle", "Vehicle Log", "Vehicle Service", "Vehicle Service Item"),
    ),
)

# ---------------------------------------------------------------- assets (§4.2)

_ASSET: tuple[Feature, ...] = (
    Feature(
        "asset.register",
        "asset",
        "Asset register and lifecycle",
        "Registering assets, categories, locations, movements and their activity trail, with "
        "QR and barcode labels and warranty, contract and inspection expiry alerts.",
        doctypes=(
            "Asset",
            "Asset Category",
            "Location",
            "Asset Movement",
            "Asset Activity",
            # An employee asking to be issued an asset from the register (PO-7, 14 Dec 2026)
            "Asset Request",
        ),
        build_pending=True,  # labels and expiry alerts are still to build (D8)
    ),
    Feature(
        "asset.depreciation",
        "asset",
        "Depreciation and book value",
        "Depreciation schedules, finance books, value adjustments and shift allocation.",
        doctypes=(
            "Asset Depreciation Schedule",
            "Asset Value Adjustment",
            "Asset Shift Allocation",
            "Asset Shift Factor",
        ),
        fields=(("Asset", "calculate_depreciation"),),
    ),
    Feature(
        "asset.client_site",
        "asset",
        "Assets at client sites under contract",
        "An asset mapped to the site it sits at and the contract that covers it.",
        doctypes=("Contract", "Contract Template", "Work Site"),
    ),
    Feature(
        "asset.maintenance",
        "asset",
        "Maintenance schedules",
        "Planned maintenance, its tasks, logs and teams.",
        doctypes=("Asset Maintenance", "Asset Maintenance Log", "Asset Maintenance Team"),
    ),
    Feature(
        "asset.verification",
        "asset",
        "Physical verification and audit runs",
        "Counting the assets that are actually there against the register. Not built, and not "
        "claimed on the website until it ships (D8).",
        build_pending=True,
    ),
    Feature(
        "asset.repair",
        "asset",
        "Repairs and spare parts",
        "Repair work orders, the parts they consume and what they cost.",
        doctypes=("Asset Repair",),
    ),
    Feature(
        "asset.capitalisation_disposal",
        "asset",
        "Capitalisation and disposal",
        "Merging assets into another, selling and scrapping.",
        doctypes=("Asset Capitalization",),
    ),
)

# ---------------------------------------------------------------- helpdesk (§4.3)

_HELPDESK: tuple[Feature, ...] = (
    Feature(
        "helpdesk.core",
        "helpdesk",
        "Tickets, SLA timers and knowledge base",
        "Tickets by email and through the portal, SLA timers, the knowledge base, saved "
        "replies, customer managers inviting their colleagues, and the outside-hours message.",
        doctypes=(
            "HD Ticket",
            "Work Site",  # any of three keys (WP7 §3.4)
            "HD Ticket Comment",
            "HD Ticket Activity",
            "HD Service Level Agreement",
            "HD Article",
            "HD Article Category",
            "HD Canned Response",
            "HD Customer",
            "HD Agent",
            "HD Agent Status",
            "HD Team",
            "HD Settings",
            "HD Service Holiday List",
            "HD Article Feedback",
            "HD Saved Reply",
            "HD Ticket Type",
            "HD Ticket Priority",
            "HD Ticket Status",
            "HD Notification",
            "HD Stopword",
            "HD Synonyms",
        ),
        requires_app="helpdesk",
        never_blocked=True,
    ),
    Feature(
        "helpdesk.assignment",
        "helpdesk",
        "Assignment rules",
        "Tickets routed to an agent by rule, round robin or by load.",
        # Only the rules on tickets: Assignment Rule is a Frappe doctype that CRM and every
        # other app use too (WP2 §5.3). The rules Helpdesk creates itself are left running
        # (W-19).
        records=("Assignment Rule[document_type=HD Ticket]",),
        methods=("helpdesk.api.assignment_rule.get_assignment_rules_list",),
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.reports",
        "helpdesk",
        "Agent metrics and reports",
        "The agent home metrics, and the response and resolution reports.",
        reports=(
            "Ticket Analytics",
            "Ticket Summary",
            "First Response Time for Tickets",
            "Support Hour Distribution",
        ),
        methods=(
            "helpdesk.api.agent_home.agent_home.*",
            "helpdesk.api.ticket_stats.*",
            "helpdesk.api.ticket_analytics.*",
            "helpdesk.api.dashboard.get_dashboard_data",
        ),
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.feedback_branding",
        "helpdesk",
        "Feedback ratings and portal branding",
        "Customer feedback ratings, and the portal's logo, banner and favicon.",
        doctypes=("HD Ticket Feedback Option", "HD Email Feedback"),
        fields=(
            ("HD Settings", "brand_logo"),
            ("HD Settings", "brand_name"),
            ("HD Settings", "favicon"),
            ("HD Settings", "banner_image"),
            ("HD Settings", "banner_preset"),
        ),
        settings=(
            ("HD Settings", "is_feedback_mandatory", 0),
            ("HD Settings", "enable_email_ticket_feedback", 0),
            ("HD Settings", "send_email_feedback_on_status", 0),
        ),
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.teams",
        "helpdesk",
        "More than one team",
        "A second team and more, each with its own queue, and restricting agents to their "
        "team's tickets.",
        # The first team is helpdesk.core; the second is refused by a write guard (W-11).
        settings=(
            ("HD Settings", "restrict_tickets_by_agent_group", 0),
            ("HD Settings", "assign_within_team", 0),
        ),
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.custom_fields",
        "helpdesk",
        "Ticket templates and custom ticket fields",
        "Ticket templates, custom ticket fields, field dependencies and saved views.",
        doctypes=("HD View", "HD Field Layout"),
        # The Default template and our own ticket fields work on every plan (§5.12).
        records=(
            "HD Ticket Template[name!=Default]",
            "Custom Field[dt=HD Ticket]",
        ),
        methods=(
            # ours: keeps custom ticket fields in step with the ticket templates
            "frappe_ticktix.plugins.helpdesk.template_sync.sync_helpdesk_template_fields",
            "frappe_ticktix.plugins.helpdesk.template_sync.get_helpdesk_template_info",
            "helpdesk.api.settings.field_dependency.*",
        ),
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.staff_on_ticket",
        "helpdesk",
        "Staff on duty at the client's site",
        "The on-duty panel and the employee a complaint is about, on a ticket. Agents and HR "
        "only. Needs HR Workforce as well (D50).",
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.whatsapp_updates",
        "helpdesk",
        "WhatsApp ticket updates",
        "WhatsApp messages to the customer when a ticket is raised, replied to or resolved, "
        "through the client's own Meta account.",
        requires_app="frappe_whatsapp",
        build_pending=True,  # frappe_whatsapp is not in the stack yet (D8)
    ),
    Feature(
        "helpdesk.erp_link",
        "helpdesk",
        "Customers shared with ERP",
        "Helpdesk customers kept in step with ERP customers.",
        doctypes=("ERPNext HD Settings",),
        settings=(("ERPNext HD Settings", "enabled", 0),),
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.multi_desk",
        "helpdesk",
        "More than one desk or brand",
        "Several desks, each with its own email inbox and SLA.",
        requires_app="helpdesk",
    ),
    Feature(
        "helpdesk.escalation",
        "helpdesk",
        "SLA escalation",
        "A ticket that breaches its SLA escalates on its own. Not built (D8).",
        requires_app="helpdesk",
        build_pending=True,
    ),
    Feature(
        "helpdesk.telephony",
        "helpdesk",
        "Helpdesk call logs",
        "Calls logged against a ticket, through the client's own Exotel or Twilio account.",
        # The telephony app Helpdesk requires (helpdesk/hooks.py required_apps).
        doctypes=(
            "TP Call Log",
            "TP Exotel Settings",
            "TP Twilio Settings",
            "TP Telephony Agent",
            "TP Telephony Phone",
        ),
        methods=("helpdesk.api.timeline.get_ticket_calls",),
        requires_app="helpdesk",
    ),
)

# ---------------------------------------------------------------- CRM (§4.4)

_CRM: tuple[Feature, ...] = (
    Feature(
        "crm.core",
        "crm",
        "Leads, deals and pipeline",
        "Leads, contacts, organisations, the pipeline, email on a deal, notes, tasks, email "
        "templates, the basic dashboard, web forms and data import.",
        doctypes=(
            "CRM Lead",
            "CRM Deal",
            "CRM Organization",
            "CRM Task",
            "CRM Note",
            "CRM Lead Status",
            "CRM Deal Status",
            "CRM Communication Status",
        ),
        modules=("FCRM",),
        roles=("CRM Agent", "CRM Viewer"),
        requires_app="crm",
    ),
    Feature(
        "crm.erp_link",
        "crm",
        "Deal to quotation and invoice",
        "Turning a won deal into a quotation and an invoice in the ERP on the same site.",
        doctypes=("ERPNext CRM Settings",),
        methods=("crm.fcrm.doctype.erpnext_crm_settings.erpnext_crm_settings.*",),
        settings=(("ERPNext CRM Settings", "enabled", 0),),
        requires_app="crm",
    ),
    Feature(
        "crm.assignment",
        "crm",
        "Assignment rules",
        "Leads and deals routed to a salesperson by rule, round robin or by load (D45).",
        records=("Assignment Rule[document_type in CRM Lead|CRM Deal]",),
        methods=("crm.api.assignment_rule.*",),
        requires_app="crm",
    ),
    Feature(
        "crm.territories",
        "crm",
        "Territories",
        "Territories, and the territory on a lead or deal (D41).",
        doctypes=("CRM Territory",),
        fields=(("CRM Lead", "territory"), ("CRM Deal", "territory")),
        requires_app="crm",
    ),
    Feature(
        "crm.telephony",
        "crm",
        "Calling",
        "Calling through the client's own Twilio or Exotel account.",
        doctypes=(
            "CRM Twilio Settings",
            "CRM Exotel Settings",
            "CRM Telephony Agent",
            "CRM Call Log",
        ),
        methods=(
            "crm.integrations.api.*",
            "crm.integrations.twilio.api.*",
            "crm.integrations.exotel.handler.*",
        ),
        settings=(("CRM Twilio Settings", "enabled", 0), ("CRM Exotel Settings", "enabled", 0)),
        requires_app="crm",
    ),
    Feature(
        "crm.whatsapp",
        "crm",
        "WhatsApp",
        "WhatsApp on a lead or deal, through the client's own Meta WhatsApp Business account.",
        requires_app="frappe_whatsapp",
        build_pending=True,  # frappe_whatsapp is not in the stack yet (D8)
    ),
    Feature(
        "crm.sales_extras",
        "crm",
        "Forecasting, SLA and enrichment",
        "Forecasting, CRM SLA, products on a deal, Facebook lead sync, branding, and "
        "enrichment run by hand.",
        doctypes=(
            "CRM Service Level Agreement",
            "CRM Product",
        ),
        modules=("Lead Syncing", "Domain Enrichment"),
        fields=(("FCRM Settings", "brand_logo"), ("FCRM Settings", "brand_name"), ("FCRM Settings", "favicon")),
        methods=("crm.domain_enrichment.api.*",),
        settings=(
            ("FCRM Settings", "enable_forecasting", 0),
            ("CRM Enrichment Settings", "enabled", 0),
        ),
        requires_app="crm",
    ),
    Feature(
        "crm.auto_enrichment",
        "crm",
        "Automatic enrichment",
        "Every new lead is enriched automatically, which crawls the lead's own website from "
        "our server.",
        settings=(("CRM Enrichment Settings", "auto_enrich", 0),),
        requires_app="crm",
        requires_feature="crm.sales_extras",
    ),
    Feature(
        "crm.sales_hierarchy",
        "crm",
        "Sales hierarchy permissions",
        "A manager sees their team's deals.",
        settings=(("FCRM Settings", "enable_sales_hierarchy", 0),),
        requires_app="crm",
    ),
    Feature(
        "crm.custom_pipeline",
        "crm",
        "Custom pipeline stages",
        "Editing the lead and deal statuses.",
        # Reading them is crm.core: every pipeline lists its stages. Only changing them is sold.
        records=("CRM Lead Status!write", "CRM Deal Status!write"),
        requires_app="crm",
    ),
    Feature(
        "crm.external_erp",
        "crm",
        "CRM linked to an ERP on another site",
        "Pointing the CRM at an ERPNext that is not on this site. Off unless a contract allows "
        "it (D15).",
        settings=(("ERPNext CRM Settings", "is_erpnext_in_different_site", 0),),
        requires_app="crm",
    ),
    Feature(
        "crm.lending_fields",
        "crm",
        "Loan, KYC and employment details",
        "Employment, income, existing loans and a loan request on a customer, and PAN, date of "
        "birth and marital status on a contact. Hidden on every plan, because they hold "
        "sensitive personal data. Switched on by contract only (D18).",
        fields=(
            ("Customer", "custom_employment_tab"),
            ("Customer", "custom_financial_tab"),
            ("Customer", "custom_existing_loan_types_section"),
            ("Customer", "custom_loan_details_tab"),
            ("Contact", "custom_kyc_details_section"),
            ("Contact", "custom_pan"),
            ("Contact", "custom_date_of_birth"),
            ("Contact", "custom_marital_status"),
            ("Address", "custom_residence_type"),
        ),
        sensitive=True,
    ),
)

# ---------------------------------------------------------------- ERP and manufacturing (§4.6)

_ERP: tuple[Feature, ...] = (
    Feature(
        "erp.accounts",
        "erp",
        "Accounts",
        "The ledger, invoices, payments and financial statements. An assets-only client never "
        "reaches these screens, though the entries their assets post still go through.",
        modules=("Accounts",),
    ),
    Feature("erp.selling", "erp", "Selling", "Quotations, sales orders and customers.", modules=("Selling",)),
    Feature("erp.buying", "erp", "Buying", "Suppliers, purchase orders and receipts.", modules=("Buying",)),
    Feature("erp.stock", "erp", "Stock", "Items, warehouses, stock entries and valuation.", modules=("Stock",)),
    Feature(
        "erp.projects",
        "erp",
        "Projects and timesheets",
        "Projects, tasks, timesheets and project profitability.",
        modules=("Projects",),
    ),
    Feature(
        "erp.pos",
        "erp",
        "Point of sale",
        "The point-of-sale screen and its profiles.",
        doctypes=("POS Profile", "POS Invoice", "POS Opening Entry", "POS Closing Entry", "POS Settings"),
        pages=("point-of-sale",),
    ),
    Feature("erp.quality", "erp", "Quality", "Quality goals, procedures, reviews and non-conformance.", modules=("Quality Management",)),
    Feature("erp.subcontracting", "erp", "Subcontracting", "Subcontracting orders, receipts and BOMs.", modules=("Subcontracting",)),
    Feature(
        "erp.maintenance",
        "erp",
        "Maintenance schedules and visits",
        "ERP maintenance schedules and visits, chosen per quote.",
        modules=("Maintenance",),
    ),
    Feature(
        "erp.multi_currency",
        "erp",
        "Multiple currencies",
        "Transacting in a currency other than the company's.",
        # The one switch ERPNext has; the rest is guards.currency (PO-10, 14 Dec 2026)
        settings=(("Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 0),),
    ),
    Feature(
        "erp.dimensions",
        "erp",
        "Accounting dimensions",
        "Reporting the ledger by dimensions of the client's own.",
        doctypes=("Accounting Dimension", "Accounting Dimension Filter"),
    ),
    Feature(
        "erp.finance_books",
        "erp",
        "Several finance books",
        "Keeping more than one set of depreciation books.",
        doctypes=("Finance Book",),
    ),
    Feature(
        "mfg.core",
        "mfg",
        "Manufacturing",
        "Bills of material, work orders, job cards and production plans.",
        modules=("Manufacturing",),
    ),
    Feature(
        "mfg.mps",
        "mfg",
        "Master production schedule",
        "The master production schedule and sales forecasting.",
        requires_feature="mfg.core",
    ),
)

# ---------------------------------------- ERPNext screens closed for every client (§4.5, D9)

_LEGACY: tuple[Feature, ...] = (
    Feature(
        "erp.legacy_crm",
        "erp",
        "The ERP's own CRM",
        "Frappe CRM is the only CRM we sell, so these duplicate screens are closed for every "
        "client, whether or not they bought CRM. An Enterprise contract can name them. "
        "ERPNext Contract is not here: it stays open for Assets and ERP (D9).",
        doctypes=(
            "Lead",
            "Opportunity",
            "Opportunity Type",
            "Opportunity Lost Reason",
            "Prospect",
            "Campaign",
            "Email Campaign",
            "Appointment",
            "Appointment Booking Settings",
            "Competitor",
            "Market Segment",
            "Sales Stage",
            "CRM Settings",
        ),
        not_published=True,
        instead="CRM",
    ),
    Feature(
        "erp.legacy_support",
        "erp",
        "The ERP's own ticketing",
        "Helpdesk is the only ticket system we sell, so these duplicate screens are closed for "
        "every client, whether or not they bought Helpdesk (D9).",
        modules=("Support",),
        not_published=True,
        instead="Helpdesk",
    ),
    Feature(
        "erp.legacy_telephony",
        "erp",
        "The ERP's own call logging",
        "Call logs and telephony settings in the ERP, closed for every client (D9).",
        modules=("Telephony",),
        not_published=True,
        instead="CRM",
    ),
)

# ---------------------------------------------------------------- operations (§7.9, D18)

_OPS: tuple[Feature, ...] = (
    Feature(
        "ops.canteen",
        "ops",
        "Canteen meal ordering",
        "A menu staff order from, and payment through the client's own Razorpay account. Not "
        "published: an ERP quote or an Enterprise contract only (D18).",
        # CustomerEmployee: a customer's own people who order meals, linked from the canteen
        # Sales Order. Used by nothing else (PO-6, 13 Dec 2026; TN §4, WP0 §7.1).
        doctypes=("POS Menu", "CustomerEmployee"),
        fields=(
            ("Sales Order", "custom_customer_order_status"),
            ("Sales Order", "custom_customer_employee"),
            ("Sales Order", "custom_payment_gateway_status"),
            ("Sales Order", "custom_payment_gateway_message"),
            ("Sales Order", "custom_payment_gateway_order_id"),
            ("Sales Order", "custom_payment_gateway_payment_id"),
        ),
        methods=(
            "frappe_ticktix.api.pos_menu.get_pos_menu",
            "frappe_ticktix.api.v1.payments.create_order",
            "frappe_ticktix.api.v1.payments.verify_payment",
        ),
        not_published=True,
    ),
)


FEATURES: tuple[Feature, ...] = (
    _PLATFORM + _CUSTOM + _HR + _ASSET + _HELPDESK + _CRM + _ERP + _LEGACY + _OPS
)

FEATURES_BY_KEY: dict[str, Feature] = {f.key: f for f in FEATURES}


# --------------------------------------------------------------------------------------
# Indexes, built once at import so a check is a dict lookup
# --------------------------------------------------------------------------------------


def _build_index(attr: str) -> dict[Any, tuple[str, ...]]:
    index: dict[Any, list[str]] = {}
    for feature in FEATURES:
        for item in getattr(feature, attr):
            index.setdefault(item, []).append(feature.key)
    return {item: tuple(keys) for item, keys in index.items()}


#: doctype -> the keys that cover it. A doctype with more than one key needs any of them.
DOCTYPE_KEYS: dict[str, tuple[str, ...]] = _build_index("doctypes")
#: doctype -> the keys that cover **writing** it, where reading it is open to every plan
AUTHORING_KEYS: dict[str, tuple[str, ...]] = _build_index("authoring_only")
#: doctypes placed by record rules (``Feature.records``), for the unplaced check
RECORD_DOCTYPES: frozenset[str] = frozenset(
    entry.split("[")[0].split("!")[0].strip() for f in FEATURES for entry in f.records
)
#: app module -> the keys that cover every doctype in it
MODULE_KEYS: dict[str, tuple[str, ...]] = _build_index("modules")
#: dotted whitelisted method -> the keys that cover it (exact paths)
METHOD_KEYS: dict[str, tuple[str, ...]] = {
    path: keys for path, keys in _build_index("methods").items() if not path.endswith(".*")
}
#: method path prefixes (``"helpdesk.api.ticket_stats."``) -> the keys that cover them
METHOD_PREFIX_KEYS: dict[str, tuple[str, ...]] = {
    path[:-1]: keys for path, keys in _build_index("methods").items() if path.endswith(".*")
}


def keys_for_method(method: str) -> tuple[str, ...]:
    """The keys that cover a whitelisted method: its exact path, else the longest prefix."""
    if method in METHOD_KEYS:
        return METHOD_KEYS[method]
    best = ""
    for prefix in METHOD_PREFIX_KEYS:
        if method.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    return METHOD_PREFIX_KEYS[best] if best else ()
#: desk page -> the keys that cover it
PAGE_KEYS: dict[str, tuple[str, ...]] = _build_index("pages")
#: report -> the keys that cover it by name, for the reports that do not follow their doctype
REPORT_KEYS: dict[str, tuple[str, ...]] = _build_index("reports")
#: workspace -> the keys that cover it
WORKSPACE_KEYS: dict[str, tuple[str, ...]] = _build_index("workspaces")
#: mobile app view -> the keys that cover it
PWA_VIEW_KEYS: dict[str, tuple[str, ...]] = _build_index("pwa_views")
#: user type -> the keys that grant it
USER_TYPE_KEYS: dict[str, tuple[str, ...]] = _build_index("user_types")

#: keys that are on for everyone, in every state (BRL-9)
ALWAYS_ON: frozenset[str] = frozenset(f.key for f in FEATURES if f.always_on)
#: keys whose action is never blocked by a limit or a billing state (BRL-6)
NEVER_BLOCKED: frozenset[str] = frozenset(f.key for f in FEATURES if f.never_blocked)
#: keys no client user ever gets
STAFF_ONLY: frozenset[str] = frozenset(f.key for f in FEATURES if f.staff_only)
#: keys that need dedicated hosting whatever the contract says (D15)
DEDICATED_ONLY: frozenset[str] = frozenset(f.key for f in FEATURES if f.requires_dedicated)
#: keys no published plan carries, so buying a higher plan does not get them (D9, D18)
NOT_PUBLISHED: frozenset[str] = frozenset(f.key for f in FEATURES if f.not_published)

#: ERPNext's own CRM, ticketing and call logging, closed for every client (D9). Hidden as if
#: they did not exist: a direct link or API call gets Frappe's "not found", with no plan
#: message (D63, WP2 §3.5). Not the same as NOT_PUBLISHED, which also holds keys sold only
#: by quote or Enterprise contract (``ops.canteen``, D18): those still get M1.
CLOSED_D9: frozenset[str] = frozenset(f.key for f in _LEGACY)


def _settings_index() -> dict[str, tuple[tuple[str, str, Any], ...]]:
    """settings doctype -> ``(key, fieldname, value_when_off)`` rows the plan owns."""
    index: dict[str, list[tuple[str, str, Any]]] = {}
    for feature in FEATURES:
        for doctype, fieldname, off_value in feature.settings:
            index.setdefault(doctype, []).append((feature.key, fieldname, off_value))
    return {doctype: tuple(rows) for doctype, rows in index.items()}


#: settings doctype -> the fields the plan forces, with the value used when the key is off
SETTINGS_OWNED: dict[str, tuple[tuple[str, str, Any], ...]] = _settings_index()


def _settings_from_limit_index() -> dict[str, tuple[tuple[str, str, str], ...]]:
    """settings doctype -> ``(key, fieldname, limit_key)`` rows the plan sets outright."""
    index: dict[str, list[tuple[str, str, str]]] = {}
    for feature in FEATURES:
        for doctype, fieldname, limit_key in feature.settings_from_limit:
            index.setdefault(doctype, []).append((feature.key, fieldname, limit_key))
    return {doctype: tuple(rows) for doctype, rows in index.items()}


#: settings doctype -> the fields whose value comes from a plan limit, not from the client
SETTINGS_FROM_LIMIT: dict[str, tuple[tuple[str, str, str], ...]] = _settings_from_limit_index()


def _fields_index() -> dict[str, tuple[tuple[str, str], ...]]:
    """doctype -> ``(key, fieldname)`` pairs stripped when the key is off."""
    index: dict[str, list[tuple[str, str]]] = {}
    for feature in FEATURES:
        for doctype, fieldname in feature.fields:
            index.setdefault(doctype, []).append((feature.key, fieldname))
    return {doctype: tuple(rows) for doctype, rows in index.items()}


#: doctype -> the fields withheld when a key is off, so only part of a shared form is withheld
FIELDS_GATED: dict[str, tuple[tuple[str, str], ...]] = _fields_index()


def keys_for_doctype(doctype: str, module: str | None = None) -> tuple[str, ...]:
    """Return the keys that cover a doctype, directly or through its module.

    A doctype named by a key wins over its module, so ``Contract`` can stay open under
    ``asset.client_site`` while the rest of the ERPNext CRM module is closed.
    """
    if doctype in DOCTYPE_KEYS:
        return DOCTYPE_KEYS[doctype]
    if module and module in MODULE_KEYS:
        return MODULE_KEYS[module]
    return ()


def keys_for_writing(doctype: str, module: str | None = None) -> tuple[str, ...]:
    """Return the keys that must be on to **write** a doctype.

    The same as :func:`keys_for_doctype` everywhere but the handful of definitions placed
    with ``authoring_only``, where the read is open and only the write is sold. Used by the
    write guard and by ``has_permission`` for the write permission types.
    """
    if doctype in AUTHORING_KEYS:
        return AUTHORING_KEYS[doctype]
    return keys_for_doctype(doctype, module)


def keys_for_navigation(doctype: str, module: str | None = None) -> tuple[str, ...]:
    """Return the keys that decide whether a doctype appears in a menu.

    Navigation follows the write, not the read. A client who cannot build a chart has no
    use for ``Dashboard Chart`` on their Build sidebar, even though the desk may read one
    to draw a page — so this folds ``authoring_only`` back in where
    :func:`keys_for_doctype` leaves it out.
    """
    return keys_for_writing(doctype, module)


def keys_for_report(report: str, ref_doctype: str | None = None) -> tuple[str, ...]:
    """Return the keys that cover a report, by its own name or by the doctype it reads.

    The doctype is the rule and the name is the exception, in that order: a report is a view
    of some data, so it belongs wherever that data belongs, and placing every report by hand
    would be a list to maintain for no gain (BRL-14). The exception exists because a report
    can read something open while itself being closed -- ``Audit System Hooks`` reports on
    ``Property Setter`` but is Ticktix staff only (§3.5).
    """
    if report in REPORT_KEYS:
        return REPORT_KEYS[report]
    if ref_doctype:
        return keys_for_doctype(ref_doctype)
    return ()


# --------------------------------------------------------------------------------------
# The BRL-14 upgrade check
# --------------------------------------------------------------------------------------

#: Modules whose doctypes are the platform itself, not a product we sell. Nothing in them is
#: gated by a product key, so the unplaced-doctype check skips them.
UNGATED_MODULES: frozenset[str] = frozenset(
    {
        "Core",
        "Desk",
        "Website",
        "Email",
        "Custom",
        "Geo",
        "Workflow",
        "Printing",
        "Social",
        "Contacts",
        "Integrations",
        "Automation",
        "Setup",
        "Utilities",
        "Communication",
        "Regional",
        "EDI",
        "Bulk Transaction",
        "ERPNext Integrations",
        "Frappe Ticktix",
    }
)

#: Doctypes the apps write about themselves, not features a client ever reaches. Gating one
#: would break the app that writes it, and leaving it unplaced would keep the upgrade check
#: shouting about it for ever, so it is named here deliberately.
UNGATED_DOCTYPES: frozenset[str] = frozenset(
    {
        "HR Telemetry Milestone",
        "India Payroll Telemetry Milestone",
    }
)

#: Apps whose doctypes we place against keys. A doctype from any other app is not ours to gate.
GATED_APPS: frozenset[str] = frozenset(
    {"erpnext", "hrms", "helpdesk", "crm", "india_payroll", "frappe_whatsapp"}
)


def unplaced_doctypes() -> list[dict[str, str]]:
    """Return the doctypes we ought to gate but have not placed against a key.

    This is the BRL-14 upgrade check: a feature that arrives in an upstream upgrade has no key,
    so it is off, and this tells us to place it. Run at migrate and reported, never acted on
    automatically.
    """
    import frappe

    rows = frappe.get_all(
        "DocType",
        fields=["name", "module", "istable", "issingle"],
        filters={"custom": 0, "istable": 0},
    )

    module_app = {
        m.name: m.app_name
        for m in frappe.get_all("Module Def", fields=["name", "app_name"])
    }

    unplaced = []
    for row in rows:
        app = module_app.get(row.module)
        if app not in GATED_APPS:
            continue
        if row.module in UNGATED_MODULES or row.name in UNGATED_DOCTYPES:
            continue
        # ``keys_for_writing``, because a doctype placed with ``authoring_only`` has been
        # placed: its read is open on purpose, not by omission.
        if keys_for_writing(row.name, row.module) or row.name in RECORD_DOCTYPES:
            continue
        unplaced.append({"doctype": row.name, "module": row.module, "app": app})

    return sorted(unplaced, key=lambda r: (r["app"], r["module"], r["doctype"]))


def export_for_control() -> list[dict[str, Any]]:
    """Export the registry for ``ticktix_control`` to sync ``Ticktix Feature`` records from.

    Our ERP runs this app like any other site, so it reads the registry in process. This is
    what makes it impossible for a plan to carry a key that no code knows about (TN §7.2).
    """
    return [
        {
            "key": f.key,
            "product": f.product,
            "label": f.label,
            "description": f.description,
            "always_on": int(f.always_on),
            "never_blocked": int(f.never_blocked),
            "staff_only": int(f.staff_only),
            "requires_dedicated": int(f.requires_dedicated),
            "requires_feature": f.requires_feature,
            "requires_app": f.requires_app,
            "build_pending": int(f.build_pending),
            "sensitive": int(f.sensitive),
        }
        for f in FEATURES
    ]
