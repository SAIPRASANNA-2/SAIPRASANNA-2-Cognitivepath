"""Supabase Storage adapter for uploaded floor maps & landmark reference photos.

Uses the official `supabase-py` SDK (`supabase.storage`) server-side with the
`service_role` key so uploads remain restricted to authorized administrator routes.
In automated tests or local dev when Supabase credentials are absent, falls back to
local disk storage (disabled on Vercel's read-only filesystem).
"""

import os
import re
import uuid
from pathlib import Path

from werkzeug.utils import secure_filename

from services.supabase_client import (
    get_supabase_admin,
    get_supabase_config,
    is_supabase_admin_configured,
)


def is_vercel_runtime() -> bool:
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def get_storage_backend() -> str:
    if is_supabase_admin_configured():
        return "supabase_sdk"
    if is_vercel_runtime():
        return "unconfigured_serverless"
    return "local"


def _guess_mime(ext: str) -> str:
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "svg": "image/svg+xml",
    }.get(ext, "application/octet-stream")


def _validate_upload(file_storage, allowed_extensions: set[str]):
    if not file_storage or not file_storage.filename:
        return None, None, None, "No file selected."
    filename = secure_filename(file_storage.filename)
    if "." not in filename:
        return None, None, None, "File must have a valid extension."
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return None, None, None, f"Unsupported file type '.{ext}'. Allowed: {', '.join(sorted(allowed_extensions))}."

    content = file_storage.read()
    file_storage.seek(0)

    if not content:
        return None, None, None, "Uploaded file is empty."

    # Guard SVG uploads against active script content
    if ext == "svg":
        text = content.decode("utf-8", errors="ignore").lower()
        if re.search(r"<script|javascript:|on\w+\s*=|<foreignobject", text):
            return None, None, None, "Uploaded SVG contains disallowed active content."

    content_type = getattr(file_storage, "mimetype", None) or _guess_mime(ext)
    return filename, content, content_type, None


def _upload_supabase_sdk(unique_name: str, folder: str, content: bytes, content_type: str):
    cfg = get_supabase_config()
    bucket = cfg["storage_bucket"]
    object_path = f"{folder.strip('/')}/{unique_name}"
    try:
        sb = get_supabase_admin()
        storage_bucket = sb.storage.from_(bucket)
        storage_bucket.upload(
            path=object_path,
            file=content,
            file_options={"content-type": content_type, "upsert": "true"},
        )
        public_url = storage_bucket.get_public_url(object_path)
    except Exception:
        return None, "Supabase Storage upload failed. Please check bucket configuration and retry."

    if isinstance(public_url, dict):
        public_url = public_url.get("publicUrl") or public_url.get("public_url") or ""
    if not public_url:
        return None, "Supabase Storage did not return a public file URL."
    return str(public_url), None


def store_uploaded_file(
    file_storage,
    target_dir: str,
    allowed_extensions: set[str],
    url_prefix: str,
    cloud_folder: str = "uploads",
):
    """Store an uploaded floor map or landmark photo safely in Supabase Storage."""
    filename, content, content_type, err = _validate_upload(file_storage, allowed_extensions)
    if err:
        return None, err

    unique_name = f"{uuid.uuid4().hex[:12]}_{filename}"
    backend = get_storage_backend()

    if backend == "supabase_sdk":
        return _upload_supabase_sdk(unique_name, cloud_folder, content, content_type)
    if backend == "unconfigured_serverless":
        return None, (
            "File uploads require Supabase Storage on serverless deployment. "
            "Configure SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, and SUPABASE_STORAGE_BUCKET."
        )

    # Local fallback only when running outside Vercel without Supabase admin key
    Path(target_dir).mkdir(parents=True, exist_ok=True)
    dest = os.path.join(target_dir, unique_name)
    with open(dest, "wb") as f:
        f.write(content)
    return f"{url_prefix.rstrip('/')}/{unique_name}", None
