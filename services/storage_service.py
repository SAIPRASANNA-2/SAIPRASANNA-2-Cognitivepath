"""Cloud Object Storage adapter for uploaded floor maps & landmark images.

Priority:
  1. Vercel Blob (when BLOB_READ_WRITE_TOKEN is configured)
  2. Supabase Storage (when SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_STORAGE_BUCKET are set)
  3. Local disk fallback (local development / unit tests ONLY — disabled on Vercel read-only fs)
"""

import os
import re
import uuid
from pathlib import Path

import requests
from werkzeug.utils import secure_filename


def is_vercel_runtime() -> bool:
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def get_storage_backend() -> str:
    if os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip():
        return "vercel_blob"
    if (
        os.environ.get("SUPABASE_URL", "").strip()
        and os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        and os.environ.get("SUPABASE_STORAGE_BUCKET", "").strip()
    ):
        return "supabase"
    if is_vercel_runtime():
        return "unconfigured_serverless"
    return "local"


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

    # Guard SVG uploads against active script content
    if ext == "svg":
        text = content.decode("utf-8", errors="ignore").lower()
        if re.search(r"<script|javascript:|on\w+\s*=|<foreignobject", text):
            return None, None, None, "Uploaded SVG contains disallowed active content."

    content_type = getattr(file_storage, "mimetype", None) or _guess_mime(ext)
    return filename, content, content_type, None


def _guess_mime(ext: str) -> str:
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "svg": "image/svg+xml",
    }.get(ext, "application/octet-stream")


def _upload_vercel_blob(unique_name: str, folder: str, content: bytes, content_type: str):
    token = os.environ["BLOB_READ_WRITE_TOKEN"].strip()
    pathname = f"cognitivepath/{folder.strip('/')}/{unique_name}"
    url = f"https://blob.vercel-storage.com/{pathname}"
    try:
        resp = requests.put(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": content_type,
                "x-add-random-suffix": "false",
                "x-content-type": content_type,
            },
            data=content,
            timeout=20,
        )
    except requests.RequestException:
        return None, "Cloud storage upload failed due to a network error. Please retry."
    if resp.status_code not in (200, 201):
        return None, f"Cloud storage rejected the upload (HTTP {resp.status_code})."
    data = resp.json() if resp.content else {}
    public_url = data.get("url")
    if not public_url:
        return None, "Cloud storage did not return a file URL."
    return public_url, None


def _upload_supabase(unique_name: str, folder: str, content: bytes, content_type: str):
    base_url = os.environ["SUPABASE_URL"].strip().rstrip("/")
    service_key = os.environ["SUPABASE_SERVICE_ROLE_KEY"].strip()
    bucket = os.environ["SUPABASE_STORAGE_BUCKET"].strip()
    object_path = f"{folder.strip('/')}/{unique_name}"
    endpoint = f"{base_url}/storage/v1/object/{bucket}/{object_path}"
    try:
        resp = requests.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {service_key}",
                "apikey": service_key,
                "Content-Type": content_type,
                "x-upsert": "true",
            },
            data=content,
            timeout=20,
        )
    except requests.RequestException:
        return None, "Supabase storage upload failed due to a network error. Please retry."
    if resp.status_code not in (200, 201):
        return None, f"Supabase storage rejected the upload (HTTP {resp.status_code})."
    public_url = f"{base_url}/storage/v1/object/public/{bucket}/{object_path}"
    return public_url, None


def store_uploaded_file(
    file_storage,
    target_dir: str,
    allowed_extensions: set[str],
    url_prefix: str,
    cloud_folder: str = "uploads",
):
    """Store an uploaded floor map or landmark photo safely in cloud storage or local disk."""
    filename, content, content_type, err = _validate_upload(file_storage, allowed_extensions)
    if err:
        return None, err

    unique_name = f"{uuid.uuid4().hex[:12]}_{filename}"
    backend = get_storage_backend()

    if backend == "vercel_blob":
        return _upload_vercel_blob(unique_name, cloud_folder, content, content_type)
    if backend == "supabase":
        return _upload_supabase(unique_name, cloud_folder, content, content_type)
    if backend == "unconfigured_serverless":
        return None, (
            "File uploads require cloud object storage in serverless deployment. "
            "Configure BLOB_READ_WRITE_TOKEN (Vercel Blob) or Supabase Storage environment variables."
        )

    # Local dev / automated test disk storage
    Path(target_dir).mkdir(parents=True, exist_ok=True)
    dest = os.path.join(target_dir, unique_name)
    with open(dest, "wb") as f:
        f.write(content)
    return f"{url_prefix.rstrip('/')}/{unique_name}", None
