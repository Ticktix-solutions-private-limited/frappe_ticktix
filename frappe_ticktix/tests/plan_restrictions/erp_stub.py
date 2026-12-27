"""A fake of our ERP for the network paths (wp8 §2.2).

Patches ``requests.post`` and the site's control config, signs replies with the test secret
the way our ERP does, and records what the site sent. Modes: ``ok``, ``timeout``,
``bad_signature``, ``schema_2``.
"""

from __future__ import annotations

import contextlib
import json
from unittest import mock

import requests

from frappe_ticktix.plugins.entitlements import contract

SITE_ID = "wp8-test-site"
SECRET = "wp8-test-secret-0123456789abcdef"
CONFIG = {"url": "https://erp.example.com", "site_id": SITE_ID, "secret": SECRET, "previous_secret": None}

HISTORY = {"months": [
	{"month": f"2026-{m:02d}", "product": "hr", "key": "hr.employees", "company": "", "basis": "Any day",
	 "value": 20 + m, "included": 20, "billable_units": m, "invoiced": True}
	for m in range(1, 13)
]}


class Response:
	def __init__(self, headers, content):
		self.headers = headers
		self.content = content
		self.status_code = 200

	def raise_for_status(self):
		return None

	def json(self):
		return json.loads(self.content)


class ErpStub:
	def __init__(self, payload=None, mode="ok"):
		self.payload = payload
		self.mode = mode
		self.calls: list[tuple[str, dict]] = []

	def reply(self, method: str, body: dict):
		if method == "get_entitlements":
			message = dict(self.payload or {})
			if self.mode == "schema_2":
				message["schema_version"] = 2
		elif method == "get_usage_history":
			message = HISTORY
		else:
			message = {"ok": True}
		headers, content = contract.signed_reply(SITE_ID, SECRET, message)
		if self.mode == "bad_signature":
			headers = {**headers, contract.HEADER_SIGNATURE: "0" * 64}
		return Response(headers, content)

	def post(self, url, data=None, headers=None, timeout=None, **_kw):
		if self.mode == "timeout":
			raise requests.Timeout("stub timeout")
		method = url.rsplit(".", 1)[-1]
		self.calls.append((method, json.loads(data) if data else {}))
		return self.reply(method, self.calls[-1][1])

	def sent(self, method: str) -> list[dict]:
		return [body for name, body in self.calls if name == method]


@contextlib.contextmanager
def erp(payload=None, mode="ok"):
	"""``with erp_stub.erp(plan_payload) as stub: plan.fetch()``"""
	stub = ErpStub(payload, mode)
	with mock.patch("requests.post", side_effect=stub.post), mock.patch(
		"frappe_ticktix.plugins.entitlements.plan.get_control_config", return_value=CONFIG
	), mock.patch("frappe_ticktix.config.config_manager.get_control_config", return_value=CONFIG):
		yield stub
