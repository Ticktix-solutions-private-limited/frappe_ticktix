"""
Everything a client sees when a plan rule touches them.

The wording is written once here and used by the desk, the mobile app, the portals and every
email, so they all say the same thing (BR-5.5, BR-9). Each text is keyed by its code from the
business document's Appendix B and passed through ``_()`` so it is translatable.

The writing rules the wording follows (Appendix B.1), for anyone adding to this file:

* **British English**: organisation, cancelled, licence (noun), programme, authorise.
* **Dates** as day, month in words, year: 7 December 2026. Never all numbers.
* **Money** in the client's billing currency, grouped for it: ₹4,950 · ₹1,20,000 · £49.50.
* **Never name GST or VAT.** The invoice shows the right tax.
* **Never write the product name or a domain.** Use ``{brand}``, which comes from the plan,
  because both may change.
* **Never hard-code a phone number or an email.** Contacts come from the plan.
* **Words to avoid:** kindly, revert (for reply), do the needful, prepone, updation, lakh or
  crore in a sentence; organization, cancelation, check (for cheque).
* **Tone:** plain, polite, direct. No exclamation marks, no blame, no jargon, no error codes.
* **Structure:** what happened, then what still works, then what to do or who to contact.
"""

from __future__ import annotations

import re
from typing import Any

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import registry
from frappe_ticktix.plugins.entitlements.plan import get_plan

# --------------------------------------------------------------------------------------
# On-screen messages (Appendix B.2)
# --------------------------------------------------------------------------------------

#: Code -> the text, with ``{placeholders}`` filled by :func:`render`.
ON_SCREEN: dict[str, str] = {
    # A feature not on the plan, for any user
    "M1": "{feature} is not included in your plan. Please ask your administrator if you need it.",
    # The same, for an administrator, who can act on it
    "M2": "{feature} is not included in your {product} {plan} plan. It is part of {higher_plan}. "
    "See your plan and usage, or email {support_email}.",
    # A free plan limit reached, for an administrator
    "M3": "Your free {product} plan includes up to {cap} {units}, and you have reached that "
    "limit. To add more, move to a paid plan. Nothing you have already entered changes.",
    # The same on a plan that is not free: a contract's ceiling, or a cap ops set (D34)
    "M3a": "Your {product} plan includes up to {cap} {units}, and you have reached that limit. "
    "To add more, please contact {support_email}. Nothing you have already entered changes.",
    # The same, for other users
    "M4": "You cannot add more {units} on the current plan. Please ask your administrator.",
    # A record made read-only by a downgrade (D13)
    "M5": "This {record} is read-only on your current plan. You can still view and download "
    "it. Your administrator can make it active again.",
    # Storage full (D16)
    "M6": "Your plan's file storage is full, so new uploads are paused. Nothing has been "
    "deleted. Please ask your administrator to free up space or increase the storage.",
    # A change blocked while the account is read-only (D14)
    "M7": "This account is read-only at the moment, so changes cannot be saved. You can still "
    "view and download everything. Please contact your administrator.",
    # Ticktix staff only (Appendix B.6, WP1 §7.3)
    "S1": "You cannot sign in to this site as {brand} staff: {reason}. Please ask ops to check "
    "your access in My client sites.",
    "S2": "The client has not approved access this time. Please contact them through the "
    "support ticket.",
    # The login page of a paused account (Appendix B.4, D14, D56)
    "P1": "This account is paused because an invoice is unpaid. Your data is safe. To restore "
    "access, or to receive a full copy of your data, please contact {brand} at {support_email} "
    "or {support_phone}.",
    "P1b": "This account is paused because it has not been used for 90 days. Your data is safe. "
    "To open it again, or to receive a full copy of your data, please contact {brand} at "
    "{support_email} or {support_phone}.",
    # No M8. A screen no published plan carries (D9) is hidden, and a direct link or API
    # call gets Frappe's normal "not found" answer, not a plan message (D63, code review
    # C-5). See checks.refuse_feature.
}

# --------------------------------------------------------------------------------------
# Banners (Appendix B.3)
# --------------------------------------------------------------------------------------

#: Code -> ``(audience, text)``. The audience decides who the banner reaches:
#: ``admin`` means the client's System Managers, ``all`` means every user.
BANNERS: dict[str, tuple[str, str]] = {
    "B1": (
        "admin",
        "You are using {n} of the {limit} {units} included in your {plan} plan.",
    ),
    # D84: never a price. The published prices are one click away (See prices); a contract
    # plan points to the contract. D81's block wording stays, without the amount.
    "B2": (
        "admin",
        "You now have {n} {units}, {over} more than the {included} in your plan. Extra {units} "
        "are charged from your next invoice.",
    ),
    "B2:contract": (
        "admin",
        "You now have {n} {units}, {over} more than the {included} in your plan. Extra {units} "
        "are charged as agreed in your contract, from your next invoice.",
    ),
    "B2:block": (
        "admin",
        "You now have {n} {units}, {over} more than the {included} in your plan. Extra {units} "
        "are charged in blocks of {block} from your next invoice.",
    ),
    "B2:block:contract": (
        "admin",
        "You now have {n} {units}, {over} more than the {included} in your plan. Extra {units} "
        "are charged in blocks of {block} as agreed in your contract, from your next invoice.",
    ),
    "B3": (
        "admin",
        "You now track {n} assets, which adds a block of 100 assets to your plan from {date}. "
        "Nothing stops working.",
    ),
    "B4": (
        "admin",
        "Invoice {number} for {amount} was due on {due_date}. Please pay by {grace_end} to "
        "keep full access.",
    ),
    "B5": (
        "all",
        "This account is read-only because invoice {number} is unpaid. You can view and "
        "download everything, and payroll for pay periods ending by {payroll_date} can still "
        "be completed. Please contact your administrator.",
    ),
    "B5a": (
        "admin",
        "Your account is read-only because invoice {number} for {amount} is unpaid. Please "
        "pay by {readonly_end} to avoid the account being paused.",
    ),
    # Read-only with no invoice to name (D78): in place of B5 and B5a, for everyone
    "B5b": (
        "all",
        "Your account is read-only because a payment is overdue. Please contact {brand}.",
    ),
    "B6": (
        "admin",
        "Your {plan} trial ends on {date}. After that your account returns to "
        "{previous_plan}. Nothing you have entered will be lost.",
    ),
    "B7": (
        "admin",
        "Your new plan includes {cap} {units}. Please choose which stay active by {date}. The "
        "rest will become read-only. Nothing is deleted. If you do not choose, the {cap} "
        "added first stay active.",
    ),
    "B8": (
        "all",
        "This site is being set up. It will be ready shortly. Questions: {support_email}.",
    ),
    "B9": (
        "admin",
        "Your {plan} trial has ended and your account is now on {previous_plan}. Nothing has "
        "been deleted. {n} {units} are read-only on this plan, and you can choose which stay "
        "active. Payroll for pay periods ending by {date} can be completed until "
        "{payroll_date}.",
    ),
    # B9 when the trial made nothing read-only (D79): the same, without that sentence.
    # Kept under its own key, not a code: it is still B9 to the client and to dismissal.
    "B9:nothing_frozen": (
        "admin",
        "Your {plan} trial has ended and your account is now on {previous_plan}. Nothing has "
        "been deleted. Payroll for pay periods ending by {date} can be completed until "
        "{payroll_date}.",
    ),
    # A staff member asks to access the site (D21, Appendix B.5 table)
    "B10": (
        "admin",
        "{staff_name} from {brand} support asks to access your account for {reason}. The "
        "request closes at {time}.",
    ),
}

#: Where the desk lives on this Frappe. It serves the desk at ``/desk/``, which is what
#: ``frappe.utils.get_url_to_form`` builds ("/desk/sales-invoice/INV-001"). Here as a
#: constant so a move back to ``/app`` is one line rather than a search.
DESK = "/desk"

#: The Plan and Usage page a client's administrators are sent to (BR-9).
PLAN_AND_USAGE = f"{DESK}/plan-and-usage"

#: Code -> the action a banner offers, as ``(label, route)``. Kept apart from the wording so
#: a link can move without the text changing. Both halves are filled through :func:`fill`,
#: so a placeholder with nothing behind it empties the link instead of raising.
BANNER_ACTIONS: dict[str, tuple[str, str]] = {
    "B1": ("See usage", PLAN_AND_USAGE),
    "B2": ("See usage", PLAN_AND_USAGE),
    "B4": ("Pay now", "{pay_link}"),
    "B5a": ("Pay now", "{pay_link}"),
    "B6": ("Keep {plan}", PLAN_AND_USAGE),
    "B7": ("Choose now", "/app/ticktix-keep-active"),
    "B9": ("See plans", "{plans_link}"),
}

# --------------------------------------------------------------------------------------
# The sign-in page of a paused account (Appendix B.4)
# --------------------------------------------------------------------------------------

# Texts WP6 needs that Appendix B does not have yet (WP6 §7.3, §8.2, §8.3). Wording from the
# WP6 spec; product owner question PO-17 asks for them to be added to Appendix B.
#: The title of the pop-up that carries an on-screen message (Appendix B.8). Without one the
#: desk shows Frappe's "Message", which tells the client nothing (UI recording, 14 Dec 2026).
TITLES: dict[str, str] = {
    "M1": "Not in your plan",
    "M2": "Not in your plan",
    "M3": "Plan limit reached",
    "M3a": "Plan limit reached",
    "M4": "Plan limit reached",
    "M5": "Read-only on your plan",
    "M6": "File storage full",
    "M7": "Account read-only",
}


def title(code: str) -> str:
    """The pop-up title for message ``code``, translated; empty for a code with none."""
    return _(TITLES[code]) if code in TITLES else ""


OTHER_TEXTS = {
    "history_unavailable": "Billing history is not available right now.",
    "request_closed": "This request has already closed.",
    "staff_waiting": "Waiting for {client} to approve your access. The request closes at {time}.",
    "staff_waiting_title": "Waiting for approval",
    "paused_title": "Account paused",
    "not_dismissible": "This notice cannot be dismissed.",
    "answer_admins_only": "Only your Company Admin can answer this request.",
    "page_admins_only": "Your plan and usage are shown to your administrators.",
}

# --------------------------------------------------------------------------------------
# Emails to the client administrator (Appendix B.5)
# --------------------------------------------------------------------------------------
#
# These are sent by ``ticktix_control`` on our ERP, which knows the invoice and the amount.
# They live here because the wording must match what the site shows, and because our ERP runs
# this app too.

EMAILS: dict[str, dict[str, str]] = {
    "E1": {
        "subject": "Invoice {number} is now overdue",
        "body": "Hello {first_name}, invoice {number} for {amount} was due on {due_date}. Your "
        "account is working normally. To keep full access, please pay by {grace_end}: "
        "{pay_link}. If you have already paid, please ignore this email.\n\nThe {brand} team",
    },
    "E2": {
        "subject": "Your {brand} account is now read-only",
        "body": "Hello {first_name}, as invoice {number} for {amount} is still unpaid, your "
        "account is now read-only. Everyone can still view and download their data, and "
        "payroll for pay periods ending by {payroll_date} can still be completed. Please pay "
        "by {readonly_end} to avoid the account being paused: {pay_link}.\n\nThe {brand} team",
    },
    "E3": {
        "subject": "Your {brand} account has been paused",
        "body": "Hello {first_name}, as invoice {number} for {amount} remains unpaid, your "
        "account has been paused and users can no longer sign in. Your data is safe. To "
        "restore access, please pay here: {pay_link}, or contact us at {support_email} or "
        "{support_phone}. If no payment is received by {date}, we will close the "
        "account.\n\nThe {brand} team",
    },
    "E4": {
        "subject": "Your {brand} account will close on {date}",
        "body": "Hello {first_name}, your account will close on {date}. Before then we will "
        "send you a full export of your data. Thirty days after closure, the data is "
        "permanently and securely deleted. To keep the account open, please contact us at "
        "{support_email}.\n\nThe {brand} team",
    },
    "E5": {
        "subject": "Your free {brand} account has been paused",
        "body": "Hello {first_name}, nobody has signed in to your free {product} account for "
        "90 days, so we have paused it. Your data is kept. To use it again, reply to this "
        "email or contact {support_email}.\n\nThe {brand} team",
    },
    "E6": {
        "subject": "Your free {brand} account will be removed on {date}",
        "body": "Hello {first_name}, your free account has not been used for a year and will "
        "be removed on {date}. If you would like a full copy of your data first, reply to this "
        "email before then.\n\nThe {brand} team",
    },
    "E7": {
        "subject": "You have reached a limit on your {product} plan",
        "body": "Hello {first_name}, you are using {n} of the {limit} {units} included in your "
        "{plan} plan. To add more, see the plans here: {plans_link}. Nothing you have already "
        "entered changes.\n\nThe {brand} team",
    },
    "E8": {
        "subject": "Your {plan} trial ends on {date}",
        "body": "Hello {first_name}, your {plan} trial ends on {date}, and your account will "
        "then return to {previous_plan}. Nothing you have entered will be lost. To keep "
        "{plan}, reply to this email or contact {support_email}.\n\nThe {brand} team",
    },
    "E9": {
        "subject": "Your {product} plan has changed",
        "body": "Hello {first_name}, from {date} your {product} plan is {plan}. The change is "
        "shown on your next invoice. You can see your plan and usage at any time in {brand} "
        "under Plan and Usage.\n\nThe {brand} team",
    },
    "E10": {
        "subject": "Thank you, your account is fully active again",
        "body": "Hello {first_name}, thank you for your payment of {amount} for invoice "
        "{number}. Your account is fully active again.\n\nThe {brand} team",
    },
    "E13": {
        # D57, BRD Appendix B.5 (draft for review). Sent by the site itself, which is the only
        # place that knows who used the CRM, when WP5 rolls out the CRM Agent seat.
        "subject": "Your CRM users are now set up",
        "body": "Hello {first_name}, CRM now counts users by a seat called CRM Agent. We have "
        "given this seat to the people who already use CRM: {user_list}. Each seat counts on "
        "your {product} plan. If someone on this list does not need CRM, remove their CRM Agent "
        "role, or ask us to. People who only need to look at CRM can have the free CRM Viewer "
        "role.\n\nThe {brand} team",
    },
    "E11": {
        "subject": "Your {plan} trial has ended",
        "body": "Hello {first_name}, your {plan} trial ended on {date} and your account is now "
        "on {previous_plan}. Nothing has been deleted: anything above this plan's limits is "
        "read-only, and you can choose what stays active under Plan and Usage. Payroll for pay "
        "periods ending by {date} can still be completed until {payroll_date}. To move to "
        "{plan}, reply to this email or contact {support_email}.\n\nThe {brand} team",
    },
}

# --------------------------------------------------------------------------------------
# Internal alerts (Appendix B.6) — to our sales and ops, never to a client
# --------------------------------------------------------------------------------------

ALERTS: dict[str, str] = {
    "A1": "A client reached a free cap, 80% of a limit, or changed asset band",
    "A2": "A client keeps trying a feature that is not in their plan",
    "A3": "A site has not fetched its plan for 1 hour, or reported usage for 8 days",
    "A4": "A lifecycle change (grace, read-only, paused, closing)",
    "A5": "A trial ends in 7 days",
    "A6": "Storage at 80% of the ceiling",
}


# --------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------


def _plan_context() -> dict[str, Any]:
    """The placeholders every message can use, taken from the plan.

    ``{brand}``, the support contacts and the links all come from our ERP, so a change of
    brand, support address or domain reaches every site within minutes and touches no text
    (TN §7.7).
    """
    plan = get_plan()
    contacts = plan.contacts
    return {
        "brand": plan.brand,
        # ``or ""``, not a .get default: the ERP sends these keys with None, which .get passes
        # through and str.format prints as "None" (Pay now went to "None", browser check 14 Dec)
        "support_email": contacts.get("support_email") or "",
        "support_phone": contacts.get("support_phone") or "",
        "plans_link": contacts.get("plans_link") or "",
        # the invoice's own payment link (WP4 §4.7), else whatever the contacts carry
        "pay_link": (plan.subscription.get("invoice") or {}).get("pay_url") or contacts.get("pay_link") or "",
    }


class _Blank(dict):
    """Leaves an unknown placeholder visibly empty rather than raising.

    A message with a missing value should still read, and must never turn into a server
    error in front of a user.
    """

    def __missing__(self, key: str) -> str:  # noqa: D105
        return ""


def tidy(text: str) -> str:
    """Clean up after a placeholder that had nothing to fill it.

    A message with a missing value should still read like a sentence. Without this, an
    unknown plan name turns "your {product} {plan} plan" into "your HR and Payroll  plan",
    and a missing support address leaves "or email ." Neither is something to show a client.
    """
    import re

    text = re.sub(r"[ \t]{2,}", " ", text)
    # A clause that ended up with nothing in it: "or email .", "contact ,"
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    # A sentence reduced to nothing but its punctuation.
    text = re.sub(r"(?<=[.!?])\s*[.,;:]", "", text)
    return text.strip()


def fill(template: str, **context: Any) -> str:
    """Fill any template with the plan's context, leaving unknown placeholders empty.

    Used for the labels and links beside a banner, which are short strings like
    ``Keep {plan}`` and ``{pay_link}``. A plain ``str.format`` raises on the first
    placeholder it cannot fill, which is how an absent pay link took the whole banner list
    down with a ``KeyError`` — and with it the Plan and Usage page. A banner is there to
    explain something to a client, so it must degrade rather than fail.
    """
    merged = _Blank({**_plan_context(), **{k: v for k, v in context.items() if v is not None}})
    return tidy(_(template).format_map(merged))


def render(code: str, **context: Any) -> str:
    """Render message ``code`` with the plan's own context plus whatever the caller passes."""
    if code in ON_SCREEN:
        template = ON_SCREEN[code]
    elif code in BANNERS:
        template = BANNERS[code][1]
    else:
        raise KeyError(f"Unknown message code {code!r}")

    merged = _Blank({**_plan_context(), **{k: v for k, v in context.items() if v is not None}})
    return tidy(_(template).format_map(merged))


def text(key: str, **context: Any) -> str:
    """One of :data:`OTHER_TEXTS`, filled like :func:`render`."""
    merged = _Blank({**_plan_context(), **{k: v for k, v in context.items() if v is not None}})
    return tidy(_(OTHER_TEXTS[key]).format_map(merged))


def render_email(code: str, **context: Any) -> dict[str, str]:
    """Render email ``code`` to ``{"subject", "body"}``."""
    email = EMAILS[code]
    merged = _Blank({**_plan_context(), **{k: v for k, v in context.items() if v is not None}})
    return {
        "subject": tidy(_(email["subject"]).format_map(merged)),
        # Not tidied as one blob: the body has deliberate blank lines before the sign-off,
        # and collapsing those would run the greeting into the closing.
        "body": "\n".join(tidy(line) for line in _(email["body"]).format_map(merged).split("\n")),
    }


def feature_label(key: str) -> str:
    """The client-facing name of a feature key.

    Messages name what the person was trying to do, in the words the website uses, never a
    key or a doctype.
    """
    feature = registry.FEATURES_BY_KEY.get(key)
    return _(feature.label) if feature else _("This feature")


def _names_its_product(plan_label: str, product_label: str) -> bool:
    """True when a plan label already carries the product's name inside it.

    Ops name their own plans, and for a quoted product "ERP (quoted)" is the obvious thing
    to type. Saying the product again in front of it is what makes the sentence read wrong.

    Matched on whole words, not as a substring: "ERP" sits inside the word "Enterprise", so
    a substring test would quietly turn "your ERP Enterprise plan" into "your Enterprise
    plan" and lose which product was meant.
    """
    if not plan_label or not product_label:
        return False
    return bool(
        re.search(rf"(?<!\w){re.escape(product_label)}(?!\w)", plan_label, re.IGNORECASE)
    )


def feature_refused(key: str, *, is_admin: bool | None = None) -> str:
    """The message for someone who has met a feature their plan does not include.

    An administrator gets M2, which names the plan that has the feature and offers a route.
    Everyone else gets M1, which tells them who to ask. Neither is a technical error (BR-5.5).

    A D9-closed key never reaches here: it is answered with "not found" by
    :func:`checks.refuse_feature` (D63). A key no published plan carries (such as one sold
    only by quote, D18) gets M1, which promises no upgrade.
    """
    if is_admin is None:
        is_admin = "System Manager" in frappe.get_roles()

    plan = get_plan()
    feature = registry.FEATURES_BY_KEY.get(key)
    product_code = feature.product if feature else None
    product = registry.PRODUCTS_BY_CODE.get(product_code or "")
    product_plan = (plan.products or {}).get(product_code or "") or {}

    if feature is not None and feature.not_published:
        return render("M1", feature=feature_label(key))

    # M2 names the client's current plan and the plan that has the feature, which only reads
    # as a sentence when we know both. On a product the client has not bought at all, or on
    # a site that has not been given a plan yet, there is nothing useful to say about an
    # upgrade, so the administrator gets M1 too and is pointed at us instead.
    if not is_admin or not product_plan.get("plan"):
        return render("M1", feature=feature_label(key))

    product_label = _(product.label) if product else ""
    plan_label = product_plan.get("plan_label") or product_plan.get("plan") or ""

    return render(
        "M2",
        feature=feature_label(key),
        # M2 reads "your {product} {plan} plan", which is right for "your HR and Payroll
        # Professional plan" but stutters when the plan label already names its product:
        # a plan ops called "ERP (quoted)" gave "your ERP ERP (quoted) plan". The plan
        # label is the one they chose, so the product gives way to it.
        product="" if _names_its_product(plan_label, product_label) else product_label,
        plan=plan_label,
        # Which plan has it is our ERP's business, not the site's: the site knows only what it
        # enforces. Where our ERP has not told us, the message still reads without it.
        higher_plan=product_plan.get("upgrade_to") or _("a higher plan"),
    )


def is_free(bought: dict[str, Any]) -> bool:
    """Whether a product's plan is a free one. An ERP that does not send ``is_free`` yet is
    read by the plan's name."""
    known = bought.get("is_free")
    return bool(known) if known is not None else bought.get("plan") == "free"


def cap_code(free: bool) -> str:
    """The administrator's message at a cap: only a free plan is called free."""
    return "M3" if free else "M3a"


def limit_refused(
    key: str, *, cap: Any, units: str, product_code: str | None = None, is_admin: bool | None = None
) -> str:
    """The message for a cap that has refused a new record (M3, M3a or M4)."""
    if is_admin is None:
        is_admin = "System Manager" in frappe.get_roles()

    if not is_admin:
        return render("M4", units=units)

    product = registry.PRODUCTS_BY_CODE.get(product_code or "")
    code = cap_code(is_free(get_plan().products.get(product_code or "") or {}))
    return render(code, product=_(product.label) if product else "", cap=cap, units=units)
