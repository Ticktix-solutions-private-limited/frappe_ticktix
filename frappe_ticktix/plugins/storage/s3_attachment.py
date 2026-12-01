"""
S3 Attachment Storage

Uploads File attachments to S3 instead of the local filesystem, driven by the
"TickTix S3 Settings" doctype (managed from the desk). It is seeded once from
the "ticktix.storage.s3" site config by
patches/migrate_s3_settings_to_doctype.py.

Ported from the standalone frappe_s3_attachment app, with the following fixes
folded in from that app's debugging session:
  - explicit endpoint_url so presigned URLs don't mismatch the signing region
  - no ACL param on upload (works with buckets that have ACLs disabled /
    Object Ownership: Bucket owner enforced + Block Public Access ON)
  - every file (public or private) is served through the signed-url redirect,
    since a bucket locked down that way never serves raw object URLs anyway
  - attached_to_doctype falls back to 'File' consistently, including in the
    migration path
"""

import datetime
import os
import random
import re
import string
import urllib.parse

import boto3
import frappe
from botocore.client import Config
from botocore.exceptions import ClientError

try:
    import magic
except ImportError:  # python-magic / libmagic not installed
    magic = None


S3_SETTINGS_DOCTYPE = "TickTix S3 Settings"
LOCAL_ONLY_DOCTYPES = ("Data Import", "Prepared Report", "Repost Item Valuation")


class _ConfigS3Settings:
    """Stand-in used only until `bench migrate` has created the settings
    doctype, so uploads keep following the site config during a deploy."""

    def __init__(self):
        from frappe_ticktix.config.config_manager import get_s3_config

        self._config = get_s3_config()
        for key, value in self._config.items():
            setattr(self, key, value)

    def get_password(self, fieldname):
        return self._config.get(fieldname)


def get_s3_settings():
    """Return the TickTix S3 Settings singleton."""
    if not frappe.db.exists("DocType", S3_SETTINGS_DOCTYPE):
        return _ConfigS3Settings()
    return frappe.get_single(S3_SETTINGS_DOCTYPE)


class S3Operations:
    def __init__(self, settings=None):
        self.settings = settings or get_s3_settings()

        region_name = self.settings.s3_region_name
        endpoint_url = "https://s3.{}.amazonaws.com".format(region_name)

        aws_key = self.settings.s3_aws_key
        aws_secret = (
            self.settings.get_password("s3_aws_secret")
            if self.settings.s3_aws_secret
            else None
        )

        if aws_key and aws_secret:
            self.S3_CLIENT = boto3.client(
                "s3",
                aws_access_key_id=aws_key,
                aws_secret_access_key=aws_secret,
                region_name=region_name,
                endpoint_url=endpoint_url,
                config=Config(signature_version="s3v4"),
            )
        else:
            self.S3_CLIENT = boto3.client(
                "s3",
                region_name=region_name,
                endpoint_url=endpoint_url,
                config=Config(signature_version="s3v4"),
            )

        self.BUCKET = self.settings.s3_bucket_name
        self.folder_name = self.settings.s3_folder_name

    def strip_special_chars(self, file_name):
        regex = re.compile("[^0-9a-zA-Z._-]")
        return regex.sub("", file_name)

    def key_generator(self, file_name, parent_doctype, parent_name):
        file_name = file_name.replace(" ", "_")
        file_name = self.strip_special_chars(file_name)
        key = "".join(
            random.choice(string.ascii_uppercase + string.digits) for _ in range(8)
        )

        today = datetime.datetime.now()
        year = today.strftime("%Y")
        month = today.strftime("%m")
        day = today.strftime("%d")

        if self.folder_name:
            return "{}/{}/{}/{}/{}/{}_{}".format(
                self.folder_name, year, month, day, parent_doctype, key, file_name
            )
        return "{}/{}/{}/{}/{}_{}".format(
            year, month, day, parent_doctype, key, file_name
        )

    def upload_files_to_s3_with_key(
        self, file_path, file_name, is_private, parent_doctype, parent_name
    ):
        if magic:
            mime_type = magic.from_file(file_path, mime=True)
        else:
            import mimetypes

            mime_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
        key = self.key_generator(file_name, parent_doctype, parent_name)

        metadata = {"ContentType": mime_type}
        if is_private:
            # S3 metadata must be ASCII (e.g. macOS screenshot names contain U+202F)
            metadata["file_name"] = urllib.parse.quote(file_name)

        try:
            self.S3_CLIENT.upload_file(
                file_path,
                self.BUCKET,
                key,
                ExtraArgs={
                    "ContentType": mime_type,
                    "Metadata": metadata,
                },
            )
        except boto3.exceptions.S3UploadFailedError:
            frappe.throw(frappe._("File Upload Failed. Please try again."))
        return key

    def delete_from_s3(self, key):
        if not self.settings.s3_delete_file_from_cloud:
            return
        try:
            self.S3_CLIENT.delete_object(Bucket=self.BUCKET, Key=key)
        except ClientError:
            frappe.throw(frappe._("Access denied: Could not delete file"))

    def get_url(self, key, file_name=None):
        expiry = self.settings.s3_signed_url_expiry_time or 120
        params = {"Bucket": self.BUCKET, "Key": key}
        if file_name:
            params["ResponseContentDisposition"] = "filename={}".format(file_name)

        return self.S3_CLIENT.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expiry
        )

    def read_file_from_s3(self, key):
        """Fetch the object body+metadata from S3 (used to proxy file bytes
        through Frappe so the browser never sees the S3 URL)."""
        return self.S3_CLIENT.get_object(Bucket=self.BUCKET, Key=key)


def s3_upload_enabled():
    settings = get_s3_settings()
    return bool(
        settings.s3_enabled
        and settings.s3_bucket_name
        and settings.s3_region_name
    )


def s3_file_regex_match(file_url):
    return re.match(
        r"^/api/method/frappe_ticktix\.plugins\.storage\.s3_attachment\.generate_file",
        file_url or "",
    )


def repoint_attach_fields(parent_doctype, parent_name, old_urls, new_url):
    """Point Attach/Attach Image columns that still hold a local file url at
    the S3 url. Covers the parent doc and its child-table rows, which keep
    their own copy of the url and are not touched by the File update."""
    if not parent_name or parent_doctype == "File" or not frappe.db.exists(
        parent_doctype, parent_name
    ):
        return

    old_urls = [u for u in set(old_urls) if u and u != new_url]
    if not old_urls:
        return

    attach_types = ("Attach", "Attach Image")
    meta = frappe.get_meta(parent_doctype)

    targets = [(parent_doctype, {"name": parent_name}, meta)]
    for table in meta.get_table_fields():
        targets.append(
            (
                table.options,
                {"parent": parent_name, "parenttype": parent_doctype},
                frappe.get_meta(table.options),
            )
        )

    for doctype, base_filters, target_meta in targets:
        for df in target_meta.fields:
            if df.fieldtype not in attach_types:
                continue
            if target_meta.issingle:
                # Single doctypes have no table (values live in tabSingles),
                # so a filtered UPDATE would fail with "Table doesn't exist".
                if frappe.db.get_single_value(doctype, df.fieldname) in old_urls:
                    frappe.db.set_single_value(
                        doctype, df.fieldname, new_url, update_modified=False
                    )
                continue
            frappe.db.set_value(
                doctype,
                {**base_filters, df.fieldname: ["in", old_urls]},
                df.fieldname,
                new_url,
                update_modified=False,
            )


def local_url_variants(file_url):
    """Raw and url-quoted spellings a local file url may be stored as."""
    return [file_url, urllib.parse.quote(file_url, safe="/")]


def file_upload_to_s3(doc, method=None):
    """doc_events hook: File.after_insert"""
    if not s3_upload_enabled():
        return

    settings = get_s3_settings()
    s3_upload = S3Operations(settings)

    path = doc.file_url
    site_path = frappe.utils.get_site_path()
    parent_doctype = doc.attached_to_doctype or "File"
    parent_name = doc.attached_to_name

    # Frappe writes these files and reads them back from disk itself, so they
    # must stay local (an S3 url breaks Prepared Reports and stock reposts)
    ignore_doctypes = set(LOCAL_ONLY_DOCTYPES) | set(
        frappe.local.conf.get("ignore_s3_upload_for_doctype") or []
    )
    if parent_doctype in ignore_doctypes:
        return

    file_path = site_path + ("/public" + path if not doc.is_private else path)
    if not os.path.exists(file_path):
        return

    key = s3_upload.upload_files_to_s3_with_key(
        file_path, doc.file_name, doc.is_private, parent_doctype, parent_name
    )

    method_path = "frappe_ticktix.plugins.storage.s3_attachment.generate_file"
    file_url = "/api/method/{0}?key={1}&file_name={2}".format(
        method_path, key, doc.file_name
    )

    old_urls = local_url_variants(path)
    frappe.db.sql(
        """UPDATE `tabFile` SET file_url=%s, folder=%s,
        old_parent=%s, content_hash=%s WHERE name=%s""",
        (file_url, "Home/Attachments", "Home/Attachments", key, doc.name),
    )
    doc.file_url = file_url
    repoint_attach_fields(parent_doctype, parent_name, old_urls, file_url)

    # Only the image field itself may be repointed at the S3 url. Every other
    # attachment (child-table Attach fields, sidebar uploads) must leave the
    # parent's profile image alone. update_modified=False keeps the form's
    # timestamp valid, otherwise the next Save fails with "Document has been
    # modified after you have opened it".
    image_field = parent_name and frappe.get_meta(parent_doctype).get("image_field")
    if image_field and doc.attached_to_field == image_field:
        frappe.db.set_value(
            parent_doctype,
            parent_name,
            image_field,
            file_url,
            update_modified=False,
        )

    frappe.db.commit()
    # Delete the local copy only once the DB points at S3, so a crash can
    # never leave a File record with a dead local url.
    remove_local_file_if_unused(file_path, path, doc.name)


def delete_from_cloud(doc, method=None):
    """doc_events hook: File.on_trash"""
    if not s3_upload_enabled():
        return
    if not s3_file_regex_match(doc.file_url):
        return
    # Records repaired by find_migrated_twin share one S3 object
    if frappe.db.exists(
        "File", {"content_hash": doc.content_hash, "name": ["!=", doc.name]}
    ):
        return
    S3Operations().delete_from_s3(doc.content_hash)


def clear_attach_fields(doc, method=None):
    """doc_events hook: File.on_trash

    Deleting an attachment from the sidebar leaves its url in the Attach field
    / child-table row it was uploaded through. Clear that value so both sides
    stay in sync (the row itself is kept)."""
    if not doc.attached_to_doctype or not doc.attached_to_name or not doc.attached_to_field:
        return
    if doc.attached_to_doctype == "File":
        return

    old_urls = local_url_variants(doc.file_url or "")
    if doc.file_name:
        folder = "/private/files/" if doc.is_private else "/files/"
        old_urls += local_url_variants(folder + doc.file_name)

    repoint_attach_fields(doc.attached_to_doctype, doc.attached_to_name, old_urls, "")


def collect_attach_urls(doc):
    """Every Attach/Attach Image value on the doc and its child rows."""
    urls = set()
    for df in doc.meta.fields:
        if df.fieldtype in ("Attach", "Attach Image") and doc.get(df.fieldname):
            urls.add(doc.get(df.fieldname))
        elif df.fieldtype in ("Table", "Table MultiSelect"):
            for row in doc.get(df.fieldname) or []:
                for rdf in row.meta.fields:
                    if rdf.fieldtype in ("Attach", "Attach Image") and row.get(
                        rdf.fieldname
                    ):
                        urls.add(row.get(rdf.fieldname))
    return urls


def delete_removed_attachments(doc, method=None):
    """doc_events hook (all doctypes): on_update.

    A file removed from an Attach field, or from a deleted/edited child-table
    row, stays behind as a File record (and an S3 object). Delete the File
    docs for urls that were on the doc before this save and are gone now.
    Only files uploaded through a field are touched, never sidebar uploads."""
    before = doc.get_doc_before_save()
    if not before or doc.doctype == "File":
        return
    if not any(
        df.fieldtype in ("Attach", "Attach Image", "Table", "Table MultiSelect")
        for df in doc.meta.fields
    ):
        return

    removed = collect_attach_urls(before) - collect_attach_urls(doc)
    if not removed:
        return

    candidates = set()
    for url in removed:
        candidates.update(local_url_variants(url))

    for name in frappe.get_all(
        "File",
        filters={
            "attached_to_doctype": doc.doctype,
            "attached_to_name": doc.name,
            "attached_to_field": ["is", "set"],
            "file_url": ["in", list(candidates)],
        },
        pluck="name",
    ):
        frappe.delete_doc("File", name, ignore_permissions=True, force=True)


@frappe.whitelist()
def generate_file(key=None, file_name=None):
    """
    Serve the S3 object's bytes directly through this site instead of
    redirecting to a presigned S3 URL, so the browser's address bar and
    network requests never show the S3 domain.

    Trade-off: the file now passes through the Frappe app server's
    memory/CPU/bandwidth on every view, instead of being served directly
    by S3 - fine for images/documents at moderate traffic, but loses S3's
    native byte-range support (video/audio seeking) and edge caching.
    """
    if not key:
        frappe.throw(frappe._("Key not found."), frappe.DoesNotExistError)

    s3_upload = S3Operations()
    try:
        s3_object = s3_upload.read_file_from_s3(key)
    except ClientError:
        frappe.throw(frappe._("File not found"), frappe.DoesNotExistError)

    frappe.local.response.filename = file_name or key.split("/")[-1]
    frappe.local.response.filecontent = s3_object["Body"].read()
    frappe.local.response.content_type = s3_object.get("ContentType")
    frappe.local.response.display_content_as = "inline"
    frappe.local.response.type = "download"


def remove_local_file_if_unused(file_path, file_url, current_name):
    """Frappe de-duplicates identical uploads into one physical file shared by
    several File docs. Only delete it once no other File doc still points at
    it, otherwise those docs are left with a dead local url."""
    if not frappe.db.exists(
        "File", {"file_url": file_url, "name": ["!=", current_name]}
    ):
        try:
            os.remove(file_path)
        except OSError:
            pass


def find_migrated_twin(doc):
    """A File doc whose shared local file was already moved to S3 through a
    sibling doc. Same name, size and privacy means same bytes, so reuse the
    sibling's S3 object instead of uploading again."""
    if not doc.file_size:
        return None
    twins = frappe.get_all(
        "File",
        filters={
            "file_name": doc.file_name,
            "file_size": doc.file_size,
            "is_private": doc.is_private,
            "name": ["!=", doc.name],
            "file_url": ["like", "/api/method/%generate_file%"],
        },
        fields=["file_url", "content_hash"],
        limit=1,
    )
    return twins[0] if twins else None


def upload_existing_file_to_s3(name, s3_upload=None):
    """Migrate a single already-local File doc to S3. Returns True if the doc
    now points at S3."""
    if not frappe.db.exists("File", name):
        return False

    doc = frappe.get_doc("File", name)
    s3_upload = s3_upload or S3Operations()

    path = doc.file_url
    site_path = frappe.utils.get_site_path()
    parent_doctype = doc.attached_to_doctype or "File"
    parent_name = doc.attached_to_name

    local_to_remove = None
    file_path = site_path + ("/public" + path if not doc.is_private else path)
    if os.path.exists(file_path):
        key = s3_upload.upload_files_to_s3_with_key(
            file_path, doc.file_name, doc.is_private, parent_doctype, parent_name
        )
        method_path = "frappe_ticktix.plugins.storage.s3_attachment.generate_file"
        file_url = "/api/method/{0}?key={1}&file_name={2}".format(
            method_path, key, doc.file_name
        )
        local_to_remove = file_path
    else:
        twin = find_migrated_twin(doc)
        if not twin:
            return False
        file_url, key = twin.file_url, twin.content_hash

    old_urls = local_url_variants(path)
    frappe.db.sql(
        """UPDATE `tabFile` SET file_url=%s, folder=%s,
        old_parent=%s, content_hash=%s WHERE name=%s""",
        (file_url, "Home/Attachments", "Home/Attachments", key, doc.name),
    )
    repoint_attach_fields(parent_doctype, parent_name, old_urls, file_url)
    frappe.db.commit()
    if local_to_remove:
        remove_local_file_if_unused(local_to_remove, path, doc.name)
    return True


MIGRATION_EVENT = "s3_migration_progress"


def _migration_job_id():
    return f"s3_migrate_existing_files::{frappe.local.site}"


@frappe.whitelist()
def migrate_existing_files():
    """Queue the migration of every local File doc to S3 as a background job
    (no web request timeout, safe to re-run: files already on S3 are skipped)."""
    if not frappe.has_permission(S3_SETTINGS_DOCTYPE, "write"):
        frappe.throw(frappe._("Insufficient permissions"))

    if not s3_upload_enabled():
        frappe.throw(
            frappe._(
                "S3 storage is not enabled/configured in TickTix S3 Settings."
            )
        )

    job = frappe.enqueue(
        "frappe_ticktix.plugins.storage.s3_attachment.run_migration_job",
        queue="long",
        timeout=4 * 60 * 60,
        job_id=_migration_job_id(),
        deduplicate=True,
        user=frappe.session.user,
    )
    if not job:
        return {"status": "already_running"}
    return {"status": "queued"}


def run_migration_job(user=None):
    """Background worker: migrate files one by one. A failure on one file is
    logged and skipped, it never aborts the rest."""
    s3_upload = S3Operations()
    files = [
        f
        for f in frappe.get_all("File", fields=["name", "file_url"])
        if f["file_url"] and not s3_file_regex_match(f["file_url"])
    ]
    total = len(files)
    migrated = 0
    skipped = []
    failed = []

    for file in files:
        try:
            if upload_existing_file_to_s3(file["name"], s3_upload):
                migrated += 1
            else:
                skipped.append(file["name"])
        except Exception:
            frappe.db.rollback()
            failed.append(file["name"])
            frappe.log_error(
                title=f"S3 migration failed for File {file['name']}",
                message=frappe.get_traceback(),
            )

    summary = frappe._(
        "S3 migration finished: {0} migrated, {1} skipped, {2} failed (of {3})."
    ).format(migrated, len(skipped), len(failed), total)
    frappe.publish_realtime(
        MIGRATION_EVENT,
        {
            "done": True,
            "migrated": migrated,
            "skipped": len(skipped),
            "failed": len(failed),
            "total": total,
            "message": summary,
        },
        user=user,
    )
    if user:
        # survives a closed browser tab: shows up in the bell icon
        frappe.get_doc(
            {
                "doctype": "Notification Log",
                "for_user": user,
                "type": "Alert",
                "subject": summary,
            }
        ).insert(ignore_permissions=True)
        frappe.db.commit()
