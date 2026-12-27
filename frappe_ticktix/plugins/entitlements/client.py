"""
Signed calls from this site to our ERP (WP1 §4.2).

The plan fetch and the usage report build their own calls; everything else that tells our
ERP something (a refused staff sign-in for alert A8, an access request for email E12) goes
through :func:`post_signed`, so the signing is done one way in one place.
"""

from __future__ import annotations

from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import contract


class NotConfigured(Exception):
    """This site has no bootstrap keys, so there is nobody to tell."""


def post_signed(method: str, body: dict[str, Any], timeout: int = 30) -> Any:
    """POST a signed body to ``ticktix_control.api.<method>`` and return its ``message``.

    Raises on any failure. Callers that must not fail (a sign-in page, for one) call
    :func:`enqueue_post` instead.
    """
    from frappe_ticktix.config.config_manager import get_control_config

    config = get_control_config()
    if not (config["url"] and config["site_id"] and config["secret"]):
        raise NotConfigured(method)

    payload = {"schema_version": contract.SCHEMA_VERSION, **body}
    headers, data = contract.signed_headers(config["site_id"], config["secret"], payload)
    url = f"{config['url']}/api/method/ticktix_control.api.{method}"

    import requests

    response = requests.post(url, data=data, headers=headers, timeout=timeout)
    response.raise_for_status()
    try:
        return response.json().get("message")
    except ValueError:
        return None


def enqueue_post(method: str, body: dict[str, Any]) -> None:
    """Send :func:`post_signed` from a background job, so the caller never waits or fails."""
    frappe.enqueue(
        "frappe_ticktix.plugins.entitlements.client.send_in_background",
        queue="short",
        method=method,
        body=body,
        enqueue_after_commit=True,
    )


def send_in_background(method: str, body: dict[str, Any]) -> None:
    try:
        post_signed(method, body)
    except NotConfigured:
        return
    except Exception as error:
        # Never the body: it can name a staff member. The method and the reason are enough.
        frappe.logger("entitlements").warning(f"Signed call {method} failed ({error})")
