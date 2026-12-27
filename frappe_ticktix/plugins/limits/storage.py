"""
The storage ceiling on uploads (WP5 §5, D38).

Frappe calls the ``before_write_file`` hook just before it writes a file's bytes, in both
upload paths (``File.save_file`` and the older ``utils/file_manager``). A ``File`` hook would be
too late: the controller has already written the bytes. A refused upload leaves no file on
disk, no File row and nothing in S3. Nothing is ever deleted to make room (BRL-8).

80% is WP3's notice; here only the ceiling refuses, with M6.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import checks

GB = 1024**3
CACHE_KEY = "ticktix:storage_used"
CACHE_SECONDS = 300


def before_write_file(file_size: int = 0, **kwargs) -> None:
    from frappe_ticktix.plugins.limits.caps import refuse, standing_down

    if standing_down() or checks.is_staff():
        return
    if _email_pull():
        return  # an incoming ticket is never lost (D28); WP3 still reports the level
    limit = checks.get_limit("platform.storage_gb")
    if not limit or limit.get("value") is None or limit.get("behaviour") == "unlimited":
        return
    ceiling = float(limit["value"]) * GB
    if used_bytes() + int(file_size or 0) > ceiling:
        refuse("platform.storage_gb", "M6", doctype="File")


#: The background job that pulls incoming mail (``EmailAccount.receive`` runs inside it).
EMAIL_PULL_JOBS = ("frappe.email.doctype.email_account.email_account.pull_from_email_account",)


def _email_pull() -> bool:
    """An attachment arriving with an email (email-to-ticket, email-to-lead).

    Frappe sets no flag while it receives mail, so the job it runs in is what tells us.
    """
    if frappe.flags.get("in_email_pull"):
        return True
    job = getattr(frappe.local, "job", None)
    return bool(job and job.get("method") in EMAIL_PULL_JOBS)


def used_bytes() -> int:
    """WP3's figure (files only, each URL once) in bytes, cached for five minutes. Uploads and
    deletions within the five minutes adjust the cached value."""
    cached = frappe.cache.get_value(CACHE_KEY)
    if cached is not None:
        return int(cached)
    from frappe_ticktix.plugins.entitlements.meters import count_now

    value = int(float(count_now("platform.storage_gb") or 0) * GB)
    frappe.cache.set_value(CACHE_KEY, value, expires_in_sec=CACHE_SECONDS)
    return value


def _adjust(delta: int) -> None:
    cached = frappe.cache.get_value(CACHE_KEY)
    if cached is not None:
        frappe.cache.set_value(CACHE_KEY, max(0, int(cached) + delta), expires_in_sec=CACHE_SECONDS)


def after_insert(doc, method=None) -> None:
    if not doc.is_folder and doc.file_size:
        _adjust(int(doc.file_size))


def on_trash(doc, method=None) -> None:
    if not doc.is_folder and doc.file_size:
        _adjust(-int(doc.file_size))
