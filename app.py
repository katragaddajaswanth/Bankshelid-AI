from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_UPLOAD_FOLDER = BASE_DIR / "uploads"
DEFAULT_DATABASE_PATH = BASE_DIR / "database.db"

MAX_REQUEST_SIZE = 16 * 1024 * 1024  # 16 MB total request payload
MAX_TEXT_FILE_SIZE = 5 * 1024 * 1024  # 5 MB for HTML, CSS, JSON
MAX_IMAGE_FILE_SIZE = 10 * 1024 * 1024  # 10 MB for PNG, JPG/JPEG
MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 120
MAX_NOTES_LENGTH = 1000
MAX_RECENT_SUBMISSIONS = 20

DEFAULT_REVIEW_STATUS = "Pending review"
REVIEW_STATUSES = {"Pending review", "Under review", "Reviewed"}
# Cap Pillow decompression limit to guard against image bombs.
Image.MAX_IMAGE_PIXELS = 40_000_000

ALLOWED_FILE_SPECS: dict[str, dict[str, Any]] = {
    "html_file": {
        "label": "HTML File",
        "category": "html",
        "extensions": {".html", ".htm"},
        "max_bytes": MAX_TEXT_FILE_SIZE,
        "accept": ".html,.htm",
    },
    "css_file": {
        "label": "CSS File",
        "category": "css",
        "extensions": {".css"},
        "max_bytes": MAX_TEXT_FILE_SIZE,
        "accept": ".css",
    },
    "metadata_file": {
        "label": "Metadata JSON",
        "category": "metadata",
        "extensions": {".json"},
        "max_bytes": MAX_TEXT_FILE_SIZE,
        "accept": ".json",
    },
    "screenshot": {
        "label": "Screenshot",
        "category": "screenshot",
        "extensions": {".png", ".jpg", ".jpeg"},
        "max_bytes": MAX_IMAGE_FILE_SIZE,
        "accept": ".png,.jpg,.jpeg,image/png,image/jpeg",
    },
}

IMAGE_FORMAT_TO_EXT = {
    "PNG": {".png"},
    "JPEG": {".jpg", ".jpeg"},
}

IMAGE_FORMAT_TO_MIME = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
}

BATCH_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SAFE_INTERNAL_REDIRECTS = {"home", "dashboard", "history"}

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("BANKSHIELD_SECRET_KEY") or secrets.token_hex(32)
app.config["UPLOAD_FOLDER"] = str(DEFAULT_UPLOAD_FOLDER)
app.config["DATABASE_PATH"] = str(DEFAULT_DATABASE_PATH)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_SIZE
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("BANKSHIELD_COOKIE_SECURE") == "1"


def get_upload_root() -> Path:
    root = Path(app.config["UPLOAD_FOLDER"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_db_path() -> Path:
    return Path(app.config["DATABASE_PATH"]).resolve()


def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_storage() -> None:
    get_upload_root()
    with closing(get_db_connection()) as conn:
        with conn:
            # Drop legacy comparison table if present.
            conn.execute("DROP TABLE IF EXISTS comparison_runs")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS upload_batches (
                    id TEXT PRIMARY KEY,
                    website_url TEXT,
                    submission_title TEXT,
                    notes TEXT,
                    review_status TEXT NOT NULL DEFAULT 'Pending review',
                    created_at TEXT NOT NULL
                )
                """
            )

            # Safe migration for pre-existing upload_batches tables without newer columns.
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(upload_batches)").fetchall()
            }
            if "submission_title" not in existing_cols:
                conn.execute("ALTER TABLE upload_batches ADD COLUMN submission_title TEXT")
            if "notes" not in existing_cols:
                conn.execute("ALTER TABLE upload_batches ADD COLUMN notes TEXT")
            if "review_status" not in existing_cols:
                conn.execute(
                    "ALTER TABLE upload_batches ADD COLUMN review_status TEXT NOT NULL DEFAULT 'Pending review'"
                )
            for column in ("reviewer_name", "review_notes", "reviewed_at"):
                if column not in existing_cols:
                    conn.execute(f"ALTER TABLE upload_batches ADD COLUMN {column} TEXT")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS uploaded_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT NOT NULL,
                    field_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    stored_filename TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    width INTEGER,
                    height INTEGER,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES upload_batches (id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_uploaded_files_batch_id
                ON uploaded_files (batch_id)
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL UNIQUE,
                    report_title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending review',
                    summary TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES upload_batches (id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reports_created_at
                ON reports (created_at DESC)
                """
            )


def format_bytes(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def format_timestamp(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return iso_str


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def is_valid_csrf_token() -> bool:
    expected = session.get("_csrf_token")
    if not expected:
        return False
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    return hmac.compare_digest(expected, provided)


def wants_json() -> bool:
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    if request.path.startswith("/api/"):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return best == "application/json" and (
        request.accept_mimetypes["application/json"]
        > request.accept_mimetypes["text/html"]
    )


def get_upload_limits() -> dict[str, Any]:
    return {
        "max_request_bytes": MAX_REQUEST_SIZE,
        "max_request_label": format_bytes(MAX_REQUEST_SIZE),
        "max_text_bytes": MAX_TEXT_FILE_SIZE,
        "max_text_label": format_bytes(MAX_TEXT_FILE_SIZE),
        "max_image_bytes": MAX_IMAGE_FILE_SIZE,
        "max_image_label": format_bytes(MAX_IMAGE_FILE_SIZE),
        "max_title_length": MAX_TITLE_LENGTH,
        "max_notes_length": MAX_NOTES_LENGTH,
    }


def resolve_upload_path(relative_path: str) -> Path | None:
    if not relative_path or "\\" in relative_path:
        return None
    root = get_upload_root()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def validate_website_url(raw_url: str) -> tuple[str | None, str | None]:
    url = raw_url.strip()
    if not url:
        return None, None
    if len(url) > MAX_URL_LENGTH:
        return None, f"Website URL must be {MAX_URL_LENGTH} characters or fewer."
    if any(ch in url for ch in ("\r", "\n", "\t", "\x00")):
        return None, "Website URL contains invalid control characters."
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None, "Website URL must start with http:// or https:// and include a valid domain."
    return url, None


def validate_text_field(
    raw_value: str,
    label: str,
    max_length: int,
) -> tuple[str | None, str | None]:
    cleaned = raw_value.strip()
    if not cleaned:
        return None, None
    if "\x00" in cleaned:
        return None, f"{label} contains invalid characters."
    if len(cleaned) > max_length:
        return None, f"{label} must be {max_length} characters or fewer."
    return cleaned, None


def sanitize_original_filename(filename: str, category: str, ext: str) -> str:
    basename = filename.replace("\\", "/").split("/")[-1].strip()
    cleaned = secure_filename(basename)
    if not cleaned:
        return f"{category}_file{ext}"
    return cleaned[:180]


def validate_uploaded_file(
    file_storage: Any,
    field_name: str,
    spec: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    raw_name = (file_storage.filename or "").strip()
    if not raw_name:
        return None, None

    label = spec["label"]
    category = spec["category"]
    allowed_exts = spec["extensions"]
    max_bytes = spec["max_bytes"]

    basename = raw_name.replace("\\", "/").split("/")[-1]
    ext = Path(basename).suffix.lower()
    if ext not in allowed_exts:
        ext_list = ", ".join(sorted(allowed_exts))
        return None, f"{label}: '{basename}' has an unsupported extension. Allowed: {ext_list}."

    data = file_storage.stream.read(max_bytes + 1)
    size_bytes = len(data)
    if size_bytes == 0:
        return None, f"{label}: '{basename}' is empty. Please choose a non-empty file."
    if size_bytes > max_bytes:
        return None, f"{label}: '{basename}' exceeds the {format_bytes(max_bytes)} limit."

    width: int | None = None
    height: int | None = None
    mime_type = "application/octet-stream"

    if category in {"html", "css"}:
        if b"\x00" in data:
            return None, f"{label}: '{basename}' appears to be binary, not a valid text file."
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None, f"{label}: '{basename}' must be UTF-8 encoded text."
        mime_type = "text/plain"
    elif category == "metadata":
        if b"\x00" in data:
            return None, f"{label}: '{basename}' appears to be binary, not valid JSON."
        try:
            json.loads(data.decode("utf-8"))
        except UnicodeDecodeError:
            return None, f"{label}: '{basename}' must be UTF-8 encoded JSON."
        except json.JSONDecodeError as exc:
            return (
                None,
                f"{label}: '{basename}' contains invalid JSON ({exc.msg} at line {exc.lineno}).",
            )
        mime_type = "application/json"
    elif category == "screenshot":
        try:
            with Image.open(io.BytesIO(data)) as img:
                img.verify()
            with Image.open(io.BytesIO(data)) as img:
                img_format = (img.format or "").upper()
                if img_format not in IMAGE_FORMAT_TO_EXT:
                    return None, f"{label}: '{basename}' must be a valid PNG or JPEG image."
                if ext not in IMAGE_FORMAT_TO_EXT[img_format]:
                    return (
                        None,
                        f"{label}: file content ({img_format}) does not match the '{ext}' extension.",
                    )
                width, height = img.size
                if width <= 0 or height <= 0:
                    return None, f"{label}: '{basename}' has invalid image dimensions."
                mime_type = IMAGE_FORMAT_TO_MIME[img_format]
        except Image.DecompressionBombError:
            return None, f"{label}: '{basename}' resolution is too large to process safely."
        except (UnidentifiedImageError, OSError, SyntaxError):
            return None, f"{label}: '{basename}' is corrupted or not a valid PNG/JPEG image."

    safe_original = sanitize_original_filename(raw_name, category, ext)
    digest = hashlib.sha256(data).hexdigest()

    return {
        "field_name": field_name,
        "category": category,
        "ext": ext,
        "original_filename": safe_original,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "sha256": digest,
        "width": width,
        "height": height,
        "data": data,
    }, None


def serialize_file_row(row: sqlite3.Row) -> dict[str, Any]:
    category = row["category"]
    file_id = row["id"]
    is_image = category == "screenshot"
    return {
        "id": file_id,
        "batch_id": row["batch_id"],
        "field_name": row["field_name"],
        "category": category,
        "category_label": ALLOWED_FILE_SPECS.get(row["field_name"], {}).get(
            "label", category.title()
        ),
        "original_filename": row["original_filename"],
        "stored_filename": row["stored_filename"],
        "mime_type": row["mime_type"],
        "size_bytes": row["size_bytes"],
        "size_label": format_bytes(row["size_bytes"]),
        "sha256": row["sha256"],
        "sha256_short": row["sha256"][:12],
        "width": row["width"],
        "height": row["height"],
        "created_at": row["created_at"],
        "created_label": format_timestamp(row["created_at"]),
        "is_image": is_image,
        "preview_url": url_for("preview_uploaded_file", file_id=file_id) if is_image else None,
        "download_url": url_for("download_uploaded_file", file_id=file_id),
        "delete_url": url_for("delete_uploaded_file", file_id=file_id),
    }


class _SubmissionHTMLParser(HTMLParser):
    """Collect form destinations and script sources without executing submitted HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, Any]] = []
        self.password_inputs: list[dict[str, Any]] = []
        self.script_sources: list[dict[str, Any]] = []
        self._form_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): value for key, value in attrs}
        line = self.getpos()[0]
        if tag.lower() == "form":
            action = (attributes.get("action") or "").strip()
            self.forms.append({"action": action, "line": line})
            self._form_stack.append(action)
        elif tag.lower() == "input" and (attributes.get("type") or "").lower() == "password":
            self.password_inputs.append({"action": self._form_stack[-1] if self._form_stack else "", "line": line})
        elif tag.lower() == "script" and attributes.get("src"):
            self.script_sources.append({"src": attributes["src"], "line": line})

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "form" and self._form_stack:
            self._form_stack.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() == "form":
            self.handle_endtag(tag)


def _normalized_origin(raw_url: str) -> tuple[str, str, int | None] | None:
    try:
        parsed = urlparse(raw_url.strip())
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return None
        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme.lower() == "https" else 80
        return parsed.scheme.lower(), parsed.hostname.lower().rstrip("."), port
    except ValueError:
        return None


def run_automated_review(website_url: str | None, file_rows: list[sqlite3.Row]) -> dict[str, Any]:
    """Run deterministic, evidence-based checks on submitted data only."""
    findings: list[dict[str, Any]] = []
    html_row = next((row for row in file_rows if row["category"] == "html"), None)
    checked_inputs: list[str] = []
    page_origin = _normalized_origin(website_url or "") if website_url else None

    if website_url:
        checked_inputs.append("submitted website URL (not fetched)")
        parsed_url = urlparse(website_url)
        if parsed_url.scheme.lower() != "https":
            findings.append({
                "code": "website_not_https", "severity": "medium",
                "title": "Submitted website URL does not use HTTPS",
                "evidence": website_url, "source": "submission URL",
            })

    if not html_row:
        checked_inputs.append("no HTML attachment provided")
        status = "Limited evidence"
        summary = (
            "Automated checks could not inspect page forms or scripts because no HTML file was attached. "
            "The submitted URL was not fetched and screenshots are not analyzed."
        )
    else:
        checked_inputs.append(f"HTML attachment: {html_row['original_filename']}")
        path = resolve_upload_path(html_row["relative_path"])
        try:
            if path is None or not path.is_file() or path.stat().st_size > MAX_TEXT_FILE_SIZE:
                raise OSError("HTML attachment is unavailable or exceeds the analysis limit.")
            html_text = path.read_text(encoding="utf-8")
            parser = _SubmissionHTMLParser()
            parser.feed(html_text)
            parser.close()

            password_forms_reported: set[tuple[str, int]] = set()
            for password_input in parser.password_inputs:
                action = password_input["action"]
                if not action:
                    continue
                target = urlparse(action)
                target_origin = _normalized_origin(urljoin(website_url or "", action))
                if target.scheme.lower() == "http":
                    findings.append({
                        "code": "password_form_http", "severity": "high",
                        "title": "Password form submits over unencrypted HTTP",
                        "evidence": action, "source": f"{html_row['original_filename']}:{password_input['line']}",
                    })
                    password_forms_reported.add((action, password_input["line"]))
                elif page_origin and target_origin and target_origin != page_origin:
                    findings.append({
                        "code": "password_form_cross_origin", "severity": "high",
                        "title": "Password form submits to a cross-origin destination",
                        "evidence": action, "source": f"{html_row['original_filename']}:{password_input['line']}",
                    })
                    password_forms_reported.add((action, password_input["line"]))

            for form in parser.forms:
                action = form["action"]
                resolved_action = urljoin(website_url or "", action) if action else ""
                target_origin = _normalized_origin(resolved_action) if action else None
                if action and urlparse(resolved_action).scheme.lower() == "http":
                    if not any(item[0] == action for item in password_forms_reported):
                        findings.append({
                            "code": "form_not_https", "severity": "medium",
                            "title": "Form submits over unencrypted HTTP",
                            "evidence": action, "source": f"{html_row['original_filename']}:{form['line']}",
                        })
                if page_origin and target_origin and target_origin != page_origin:
                    if not any(item[0] == action for item in password_forms_reported):
                        findings.append({
                            "code": "form_cross_origin", "severity": "medium",
                            "title": "Form submits data to a different origin",
                            "evidence": action, "source": f"{html_row['original_filename']}:{form['line']}",
                        })

            external_scripts: dict[str, int] = {}
            for script in parser.script_sources:
                source = script["src"] or ""
                script_origin = _normalized_origin(urljoin(website_url or "", source))
                if page_origin and script_origin and script_origin != page_origin:
                    external_scripts.setdefault(source, script["line"])
            for source in sorted(external_scripts):
                findings.append({
                    "code": "external_script", "severity": "info",
                    "title": "Page loads a script from another origin",
                    "evidence": source,
                    "source": f"{html_row['original_filename']}:{external_scripts[source]}",
                })

            if findings:
                status = "Indicators found"
                summary = f"Automated static checks found {len(findings)} indicator(s) in the submitted URL and HTML. Review the evidence below; this is not a phishing verdict."
            else:
                status = "No indicators found"
                summary = (
                    "No configured indicators were found in the submitted URL and HTML. "
                    "This does not establish that the website is safe; the URL was not fetched and visual content was not analyzed."
                )
        except (OSError, UnicodeDecodeError, ValueError):
            status = "Limited evidence"
            summary = "The HTML attachment could not be analyzed. No verdict was produced; inspect the attachment manually."
            findings.append({
                "code": "html_analysis_unavailable", "severity": "info",
                "title": "HTML analysis unavailable", "evidence": "Attachment could not be read as UTF-8 HTML.",
                "source": html_row["original_filename"],
            })

    return {
        "engine": "BankShield deterministic static checks",
        "version": 1,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "summary": summary,
        "checked_inputs": checked_inputs,
        "findings": findings,
        "limitations": [
            "The submitted website URL is not fetched.",
            "Uploaded HTML is inspected as text and is never executed.",
            "Screenshots and visual brand resemblance are not analyzed.",
            "No risk score or safe/unsafe verdict is generated.",
        ],
    }


def _build_report_payload(
    *,
    report_id: str,
    batch_row: sqlite3.Row,
    files: list[dict[str, Any]],
    created_at: str,
    updated_at: str,
    automated_review: dict[str, Any],
) -> dict[str, Any]:
    batch_id = batch_row["id"]
    title = batch_row["submission_title"] or f"Submission {batch_id[:8]}"
    status = batch_row["review_status"] or DEFAULT_REVIEW_STATUS
    screenshot_files = [f for f in files if f["category"] == "screenshot"]
    return {
        "report_id": report_id,
        "submission_id": batch_id,
        "short_id": batch_id[:8],
        "report_title": f"BankShield AI Report — {title}",
        "submission_title": title,
        "website_url": batch_row["website_url"],
        "notes": batch_row["notes"],
        "status": status,
        "review_status": status,
        "reviewer_name": batch_row["reviewer_name"],
        "review_notes": batch_row["review_notes"],
        "reviewed_at": batch_row["reviewed_at"],
        "summary": automated_review["summary"],
        "automated_review": automated_review,
        "submitted_at": batch_row["created_at"],
        "submitted_label": format_timestamp(batch_row["created_at"]),
        "report_created_at": created_at,
        "report_updated_at": updated_at,
        "file_count": len(files),
        "screenshot_count": len(screenshot_files),
        "total_bytes": sum(f["size_bytes"] for f in files),
        "total_size_label": format_bytes(sum(f["size_bytes"] for f in files)),
        "files": [
            {
                "id": f["id"],
                "category": f["category"],
                "category_label": f["category_label"],
                "original_filename": f["original_filename"],
                "mime_type": f["mime_type"],
                "size_bytes": f["size_bytes"],
                "size_label": f["size_label"],
                "sha256": f["sha256"],
                "width": f["width"],
                "height": f["height"],
                "uploaded_at": f["created_at"],
            }
            for f in files
        ],
    }


def upsert_report_for_batch(conn: sqlite3.Connection, batch_id: str) -> str | None:
    """Create or refresh the stored SQLite report record for a submission batch."""
    batch_row = conn.execute(
        """
        SELECT id, website_url, submission_title, notes, review_status, reviewer_name, review_notes, reviewed_at, created_at
        FROM upload_batches
        WHERE id = ?
        """,
        (batch_id,),
    ).fetchone()
    if not batch_row:
        return None

    file_rows = conn.execute(
        """
        SELECT id, batch_id, field_name, category, original_filename,
               stored_filename, relative_path, mime_type, size_bytes,
               sha256, width, height, created_at
        FROM uploaded_files
        WHERE batch_id = ?
        ORDER BY id ASC
        """,
        (batch_id,),
    ).fetchall()
    files = [serialize_file_row(r) for r in file_rows]
    automated_review = run_automated_review(batch_row["website_url"], file_rows)

    existing = conn.execute(
        "SELECT id, created_at FROM reports WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()

    now_iso = datetime.now(timezone.utc).isoformat()
    report_id = existing["id"] if existing else uuid.uuid4().hex
    created_at = existing["created_at"] if existing else now_iso

    payload = _build_report_payload(
        report_id=report_id,
        batch_row=batch_row,
        files=files,
        created_at=created_at,
        updated_at=now_iso,
        automated_review=automated_review,
    )
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)

    if existing:
        conn.execute(
            """
            UPDATE reports
            SET report_title = ?, status = ?, summary = ?, report_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                payload["report_title"],
                payload["status"],
                payload["summary"],
                serialized,
                now_iso,
                report_id,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO reports (
                id, batch_id, report_title, status, summary, report_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report_id,
                batch_id,
                payload["report_title"],
                payload["status"],
                payload["summary"],
                serialized,
                created_at,
                now_iso,
            ),
        )
    return report_id


def ensure_automated_reports(conn: sqlite3.Connection) -> None:
    """Backfill automated results into legacy reports without replacing user data."""
    stale_reports = conn.execute(
        """
        SELECT b.id FROM upload_batches b
        LEFT JOIN reports r ON r.batch_id = b.id
        WHERE r.id IS NULL OR r.report_json NOT LIKE '%automated_review%'
        """
    ).fetchall()
    if stale_reports:
        with conn:
            for stale in stale_reports:
                upsert_report_for_batch(conn, stale["id"])


def render_report_text(report: dict[str, Any]) -> str:
    automated = report.get("automated_review") or {}
    lines = [
        "============================================================",
        "BankShield AI — Website Submission Report",
        "============================================================",
        f"Report ID:        {report['report_id']}",
        f"Submission ID:    {report['submission_id']}",
        f"Title:            {report['submission_title']}",
        f"Review Status:    {report['status']}",
        f"Automated Check:  {automated.get('status', 'Unavailable')}",
        f"Analyzed At:      {automated.get('analyzed_at', 'Unavailable')}",
        f"Reviewer:         {report.get('reviewer_name') or 'Not provided'}",
        f"Review Timestamp: {report.get('reviewed_at') or 'Not reviewed'}",
        f"Website URL:      {report['website_url'] or 'Not provided'}",
        f"Submitted At:     {report['submitted_label']}",
        f"Total Files:      {report['file_count']} ({report['total_size_label']})",
        f"Screenshots:      {report['screenshot_count']}",
        "",
        "Review Summary:",
        f"  {report['summary']}",
    ]
    lines.extend(["", "Automated Check Findings:"])
    if automated.get("findings"):
        for finding in automated["findings"]:
            lines.append(
                f"  [{finding['severity'].upper()}] {finding['title']} — "
                f"{finding['evidence']} ({finding['source']})"
            )
    else:
        lines.append("  None found by the configured checks.")
    if automated.get("limitations"):
        lines.extend(["", "Analysis Limitations:"])
        lines.extend(f"  - {limitation}" for limitation in automated["limitations"])
    if report.get("notes"):
        lines.extend(["", "Submission Notes:", f"  {report['notes']}"])
    lines.extend(["", "Review Notes:", f"  {report.get('review_notes') or 'None'}"])

    lines.extend(["", "Attached Files:"])
    if report["files"]:
        for idx, f in enumerate(report["files"], start=1):
            dims = f" ({f['width']}x{f['height']} px)" if f.get("width") and f.get("height") else ""
            lines.append(
                f"  {idx}. [{f['category'].upper()}] {f['original_filename']} "
                f"- {f['size_label']}{dims} | SHA-256: {f['sha256']}"
            )
    else:
        lines.append("  None (URL-only submission).")

    lines.extend(
        [
            "",
            "Security Note:",
            "  Uploaded HTML, CSS, and JSON files are stored inertly and are never executed.",
            "============================================================",
        ]
    )
    return "\n".join(lines) + "\n"


def get_dashboard_stats() -> dict[str, Any]:
    init_storage()
    with closing(get_db_connection()) as conn:
        ensure_automated_reports(conn)
        total_submissions = conn.execute(
            "SELECT COUNT(*) AS cnt FROM upload_batches"
        ).fetchone()["cnt"]
        pending_review = conn.execute(
            "SELECT COUNT(*) AS cnt FROM upload_batches WHERE review_status = ?",
            (DEFAULT_REVIEW_STATUS,),
        ).fetchone()["cnt"]
        under_review = conn.execute(
            "SELECT COUNT(*) AS cnt FROM upload_batches WHERE review_status = 'Under review'"
        ).fetchone()["cnt"]
        reviewed = conn.execute(
            "SELECT COUNT(*) AS cnt FROM upload_batches WHERE review_status = 'Reviewed'"
        ).fetchone()["cnt"]
        total_files = conn.execute(
            "SELECT COUNT(*) AS cnt FROM uploaded_files"
        ).fetchone()["cnt"]
        screenshots_uploaded = conn.execute(
            "SELECT COUNT(*) AS cnt FROM uploaded_files WHERE category = 'screenshot'"
        ).fetchone()["cnt"]
        reports_stored = conn.execute(
            "SELECT COUNT(*) AS cnt FROM reports"
        ).fetchone()["cnt"]
        analysis_counts = {"Indicators found": 0, "No indicators found": 0, "Limited evidence": 0}
        for report_row in conn.execute("SELECT report_json FROM reports").fetchall():
            try:
                analysis = json.loads(report_row["report_json"]).get("automated_review", {})
                if analysis.get("status") in analysis_counts:
                    analysis_counts[analysis["status"]] += 1
            except (TypeError, json.JSONDecodeError):
                continue
        total_bytes = conn.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) AS total FROM uploaded_files"
        ).fetchone()["total"]

    return {
        "total_submissions": total_submissions,
        "pending_review": pending_review,
        "automated_indicators_found": analysis_counts["Indicators found"],
        "automated_no_indicators": analysis_counts["No indicators found"],
        "automated_limited_evidence": analysis_counts["Limited evidence"],
        "under_review": under_review,
        "reviewed": reviewed,
        "total_files": total_files,
        "screenshots_uploaded": screenshots_uploaded,
        "reports_stored": reports_stored,
        "total_bytes": total_bytes,
        "total_size_label": format_bytes(total_bytes),
    }


def _serialize_batch(
    batch_row: sqlite3.Row,
    files: list[dict[str, Any]],
    report_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_row["id"]
    total_bytes = sum(f["size_bytes"] for f in files)
    screenshot_file = next((f for f in files if f["category"] == "screenshot"), None)
    try:
        stored_report = json.loads(batch_row["report_json"] or "{}")
    except (KeyError, TypeError, json.JSONDecodeError):
        stored_report = {}
    return {
        "id": bid,
        "short_id": bid[:8],
        "submission_title": batch_row["submission_title"] or f"Submission {bid[:8]}",
        "website_url": batch_row["website_url"],
        "notes": batch_row["notes"],
        "review_status": batch_row["review_status"] or DEFAULT_REVIEW_STATUS,
        "reviewer_name": batch_row["reviewer_name"],
        "review_notes": batch_row["review_notes"],
        "reviewed_at": batch_row["reviewed_at"],
        "reviewed_label": format_timestamp(batch_row["reviewed_at"]) if batch_row["reviewed_at"] else "Not reviewed",
        "automated_review": stored_report.get("automated_review"),
        "created_at": batch_row["created_at"],
        "created_label": format_timestamp(batch_row["created_at"]),
        "file_count": len(files),
        "has_screenshot": screenshot_file is not None,
        "screenshot_preview_url": screenshot_file["preview_url"] if screenshot_file else None,
        "total_bytes": total_bytes,
        "total_size_label": format_bytes(total_bytes),
        "files": files,
        "report_id": report_id,
        "report_url": url_for("view_report", batch_id=bid),
        "report_download_json_url": url_for("download_report", batch_id=bid, format="json"),
        "report_download_txt_url": url_for("download_report", batch_id=bid, format="txt"),
        "delete_url": url_for("delete_upload_batch", batch_id=bid),
    }


def fetch_submissions(limit: int = MAX_RECENT_SUBMISSIONS) -> list[dict[str, Any]]:
    init_storage()
    with closing(get_db_connection()) as conn:
        ensure_automated_reports(conn)
        batch_rows = conn.execute(
            """
            SELECT b.id, b.website_url, b.submission_title, b.notes,
                   b.review_status, b.reviewer_name, b.review_notes, b.reviewed_at, b.created_at, r.id AS report_id, r.report_json
            FROM upload_batches b
            LEFT JOIN reports r ON r.batch_id = b.id
            ORDER BY b.created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        if not batch_rows:
            return []

        batch_ids = [row["id"] for row in batch_rows]
        placeholders = ",".join("?" for _ in batch_ids)
        file_rows = conn.execute(
            f"""
            SELECT id, batch_id, field_name, category, original_filename,
                   stored_filename, relative_path, mime_type, size_bytes,
                   sha256, width, height, created_at
            FROM uploaded_files
            WHERE batch_id IN ({placeholders})
            ORDER BY id ASC
            """,
            batch_ids,
        ).fetchall()

    files_by_batch: dict[str, list[dict[str, Any]]] = {bid: [] for bid in batch_ids}
    for row in file_rows:
        files_by_batch[row["batch_id"]].append(serialize_file_row(row))

    return [
        _serialize_batch(row, files_by_batch.get(row["id"], []), row["report_id"])
        for row in batch_rows
    ]


def fetch_submission_by_id(batch_id: str) -> dict[str, Any] | None:
    if not BATCH_ID_RE.match(batch_id):
        return None
    init_storage()
    with closing(get_db_connection()) as conn:
        batch_row = conn.execute(
            """
            SELECT b.id, b.website_url, b.submission_title, b.notes,
                   b.review_status, b.reviewer_name, b.review_notes, b.reviewed_at, b.created_at, r.id AS report_id, r.report_json
            FROM upload_batches b
            LEFT JOIN reports r ON r.batch_id = b.id
            WHERE b.id = ?
            """,
            (batch_id,),
        ).fetchone()
        if not batch_row:
            return None
        file_rows = conn.execute(
            """
            SELECT id, batch_id, field_name, category, original_filename,
                   stored_filename, relative_path, mime_type, size_bytes,
                   sha256, width, height, created_at
            FROM uploaded_files
            WHERE batch_id = ?
            ORDER BY id ASC
            """,
            (batch_id,),
        ).fetchall()

    files = [serialize_file_row(row) for row in file_rows]
    return _serialize_batch(batch_row, files, batch_row["report_id"])


def fetch_report_by_batch_id(batch_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not BATCH_ID_RE.match(batch_id):
        return None, None
    init_storage()
    with closing(get_db_connection()) as conn:
        with conn:
            created_id = upsert_report_for_batch(conn, batch_id)
        if not created_id:
            return None, None
        row = conn.execute("SELECT report_json FROM reports WHERE batch_id = ?", (batch_id,)).fetchone()
    submission = fetch_submission_by_id(batch_id)
    if not row or not submission:
        return None, None
    return json.loads(row["report_json"]), submission


def render_dashboard(
    *,
    status_code: int = 200,
    success_message: str | None = None,
    errors: list[str] | None = None,
    field_errors: dict[str, str] | None = None,
    latest_batch: dict[str, Any] | None = None,
    form_values: dict[str, str] | None = None,
) -> tuple[str, int]:
    submissions = fetch_submissions()
    stats = get_dashboard_stats()
    return (
        render_template(
            "dashboard.html",
            csrf_token=get_csrf_token(),
            upload_limits=get_upload_limits(),
            stats=stats,
            recent_batches=submissions,
            success_message=success_message,
            errors=errors or [],
            field_errors=field_errors or {},
            latest_batch=latest_batch,
            form_values=form_values or {},
        ),
        status_code,
    )


def build_error_response(
    message: str,
    status_code: int,
    *,
    errors: list[str] | None = None,
    field_errors: dict[str, str] | None = None,
    form_values: dict[str, str] | None = None,
):
    error_list = errors if errors else [message]
    if wants_json():
        return (
            jsonify(
                {
                    "ok": False,
                    "message": message,
                    "errors": error_list,
                    "field_errors": field_errors or {},
                }
            ),
            status_code,
        )
    return render_dashboard(
        status_code=status_code,
        errors=error_list,
        field_errors=field_errors or {},
        form_values=form_values,
    )


def get_safe_redirect_endpoint(raw_next: str | None) -> str:
    if raw_next in SAFE_INTERNAL_REDIRECTS:
        return raw_next
    return "dashboard"


def cleanup_empty_batch_dir(batch_id: str) -> None:
    if not BATCH_ID_RE.match(batch_id):
        return
    batch_dir = resolve_upload_path(batch_id)
    if batch_dir and batch_dir.is_dir():
        try:
            next(batch_dir.iterdir())
        except StopIteration:
            batch_dir.rmdir()


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), geolocation=(), microphone=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' blob:; style-src 'self'; "
        "script-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'",
    )
    return response


@app.route("/")
def home():
    stats = get_dashboard_stats()
    recent_submissions = fetch_submissions(limit=5)
    return render_template(
        "index.html",
        csrf_token=get_csrf_token(),
        stats=stats,
        recent_submissions=recent_submissions,
    )


@app.route("/dashboard")
def dashboard():
    return render_dashboard()


@app.route("/history")
def history():
    submissions = fetch_submissions(limit=200)
    stats = get_dashboard_stats()
    return render_template(
        "history.html",
        batches=submissions,
        stats=stats,
        csrf_token=get_csrf_token(),
    )


@app.route("/reports/<batch_id>", methods=["GET"])
def view_report(batch_id: str):
    report, submission = fetch_report_by_batch_id(batch_id)
    if not report or not submission:
        if wants_json():
            return jsonify({"ok": False, "message": "Submission report not found."}), 404
        return render_dashboard(
            status_code=404,
            errors=["The requested submission report was not found."],
        )

    if wants_json():
        return jsonify({"ok": True, "report": report})

    return render_template(
        "report.html",
        report=report,
        submission=submission,
        csrf_token=get_csrf_token(),
    )


@app.route("/reports/<batch_id>/review", methods=["POST"])
def save_review(batch_id: str):
    if not is_valid_csrf_token():
        return build_error_response("Security verification failed. Refresh and try again.", 403)
    if not BATCH_ID_RE.match(batch_id):
        abort(404)
    status = (request.form.get("review_status") or "").strip()
    reviewer = (request.form.get("reviewer_name") or "").strip()
    notes = (request.form.get("review_notes") or "").strip()
    errors = []
    if status not in REVIEW_STATUSES:
        errors.append("Choose a valid review status.")
    if len(reviewer) > 120:
        errors.append("Reviewer name must be 120 characters or fewer.")
    if len(notes) > 4000:
        errors.append("Review notes must be 4000 characters or fewer.")
    if errors:
        return build_error_response("Review could not be saved.", 400, errors=errors)
    timestamp = datetime.now(timezone.utc).isoformat()
    with closing(get_db_connection()) as conn:
        with conn:
            exists = conn.execute("SELECT 1 FROM upload_batches WHERE id = ?", (batch_id,)).fetchone()
            if not exists:
                abort(404)
            conn.execute(
                "UPDATE upload_batches SET review_status = ?, reviewer_name = ?, review_notes = ?, reviewed_at = ? WHERE id = ?",
                (status, reviewer or None, notes or None, timestamp, batch_id),
            )
            upsert_report_for_batch(conn, batch_id)
    if wants_json():
        report, _ = fetch_report_by_batch_id(batch_id)
        return jsonify({"ok": True, "message": "Review saved.", "report": report, "stats": get_dashboard_stats()})
    return redirect(url_for("view_report", batch_id=batch_id, review_saved="1"))


@app.route("/reports/<batch_id>/download", methods=["GET"])
def download_report(batch_id: str):
    report, _submission = fetch_report_by_batch_id(batch_id)
    if not report:
        abort(404)

    fmt = (request.args.get("format") or "json").strip().lower()
    if fmt == "json":
        body = json.dumps(report, ensure_ascii=False, indent=2)
        mimetype = "application/json; charset=utf-8"
        filename = f"bankshield_report_{batch_id[:8]}.json"
    elif fmt in {"txt", "text"}:
        body = render_report_text(report)
        mimetype = "text/plain; charset=utf-8"
        filename = f"bankshield_report_{batch_id[:8]}.txt"
    else:
        return build_error_response(
            "Unsupported report format. Use 'json' or 'txt'.",
            400,
        )

    response = Response(body, status=200, mimetype=mimetype)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Content-Security-Policy"] = "sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


@app.route("/upload", methods=["POST"])
def upload_files():
    if not is_valid_csrf_token():
        return build_error_response(
            "Security verification failed (invalid or missing CSRF token). Please refresh the page and try again.",
            403,
        )

    raw_url = request.form.get("website_url", "")
    raw_title = request.form.get("submission_title", "")
    raw_notes = request.form.get("notes", "")
    form_values = {
        "website_url": raw_url.strip(),
        "submission_title": raw_title.strip(),
        "notes": raw_notes.strip(),
    }

    errors: list[str] = []
    field_errors: dict[str, str] = {}

    website_url, url_error = validate_website_url(raw_url)
    if url_error:
        errors.append(url_error)
        field_errors["website_url"] = url_error

    submission_title, title_error = validate_text_field(
        raw_title, "Submission Title", MAX_TITLE_LENGTH
    )
    if title_error:
        errors.append(title_error)
        field_errors["submission_title"] = title_error

    notes, notes_error = validate_text_field(raw_notes, "Notes", MAX_NOTES_LENGTH)
    if notes_error:
        errors.append(notes_error)
        field_errors["notes"] = notes_error

    validated_files: list[dict[str, Any]] = []
    for field_name, spec in ALLOWED_FILE_SPECS.items():
        storage = request.files.get(field_name)
        if storage is None or not (storage.filename or "").strip():
            continue
        parsed, file_error = validate_uploaded_file(storage, field_name, spec)
        if file_error:
            errors.append(file_error)
            field_errors[field_name] = file_error
        elif parsed:
            validated_files.append(parsed)

    if not errors and not validated_files and not website_url:
        errors.append(
            "Please enter a website URL or upload at least one supported file (screenshot, HTML, CSS, or JSON)."
        )

    if errors:
        return build_error_response(
            "Submission validation failed. Please review the highlighted issues.",
            400,
            errors=errors,
            field_errors=field_errors,
            form_values=form_values,
        )

    batch_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat()
    upload_root = get_upload_root()
    batch_dir = (upload_root / batch_id).resolve()

    try:
        batch_dir.relative_to(upload_root)
    except ValueError:
        return build_error_response("Invalid upload destination.", 500)

    saved_records: list[tuple[dict[str, Any], str, str]] = []
    try:
        if validated_files:
            batch_dir.mkdir(parents=True, exist_ok=False)

        for item in validated_files:
            stored_filename = f"{item['category']}_{uuid.uuid4().hex[:12]}{item['ext']}"
            relative_path = f"{batch_id}/{stored_filename}"
            target_path = resolve_upload_path(relative_path)
            if target_path is None:
                raise RuntimeError("Resolved path escaped uploads directory.")
            target_path.write_bytes(item["data"])
            saved_records.append((item, stored_filename, relative_path))

        init_storage()
        with closing(get_db_connection()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO upload_batches (
                        id, website_url, submission_title, notes, review_status, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        website_url,
                        submission_title,
                        notes,
                        DEFAULT_REVIEW_STATUS,
                        created_at,
                    ),
                )
                for item, stored_filename, relative_path in saved_records:
                    conn.execute(
                        """
                        INSERT INTO uploaded_files (
                            batch_id, field_name, category, original_filename,
                            stored_filename, relative_path, mime_type,
                            size_bytes, sha256, width, height, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            batch_id,
                            item["field_name"],
                            item["category"],
                            item["original_filename"],
                            stored_filename,
                            relative_path,
                            item["mime_type"],
                            item["size_bytes"],
                            item["sha256"],
                            item["width"],
                            item["height"],
                            created_at,
                        ),
                    )
                upsert_report_for_batch(conn, batch_id)
    except Exception:
        if batch_dir.exists():
            shutil.rmtree(batch_dir, ignore_errors=True)
        app.logger.exception("Failed to save submission %s", batch_id)
        return build_error_response(
            "An unexpected error occurred while saving your submission. Please try again.",
            500,
            form_values=form_values,
        )

    batch = fetch_submission_by_id(batch_id)
    stats = get_dashboard_stats()
    file_count = len(saved_records)
    if file_count > 0:
        message = f"Submission {batch_id[:8]} saved with {file_count} file(s). Status: {DEFAULT_REVIEW_STATUS}."
    else:
        message = f"URL submission {batch_id[:8]} saved. Status: {DEFAULT_REVIEW_STATUS}."

    if wants_json():
        return jsonify({"ok": True, "message": message, "batch": batch, "stats": stats}), 201

    return render_dashboard(
        status_code=201,
        success_message=message,
        latest_batch=batch,
    )


@app.route("/uploads/<int:file_id>/preview", methods=["GET"])
def preview_uploaded_file(file_id: int):
    init_storage()
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            """
            SELECT category, original_filename, relative_path, mime_type
            FROM uploaded_files
            WHERE id = ?
            """,
            (file_id,),
        ).fetchone()

    if not row or row["category"] != "screenshot":
        abort(404)
    if row["mime_type"] not in IMAGE_FORMAT_TO_MIME.values():
        abort(404)

    file_path = resolve_upload_path(row["relative_path"])
    if file_path is None or not file_path.is_file():
        abort(404)

    response = send_file(
        file_path,
        mimetype=row["mime_type"],
        as_attachment=False,
        download_name=row["original_filename"],
    )
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "private, max-age=300"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/uploads/<int:file_id>/download", methods=["GET"])
def download_uploaded_file(file_id: int):
    init_storage()
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            """
            SELECT original_filename, relative_path
            FROM uploaded_files
            WHERE id = ?
            """,
            (file_id,),
        ).fetchone()

    if not row:
        abort(404)

    file_path = resolve_upload_path(row["relative_path"])
    if file_path is None or not file_path.is_file():
        abort(404)

    response = send_file(
        file_path,
        mimetype="application/octet-stream",
        as_attachment=True,
        download_name=row["original_filename"],
    )
    response.headers["Content-Security-Policy"] = "sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


@app.route("/uploads/<int:file_id>/delete", methods=["POST", "DELETE"])
@app.route("/api/uploads/<int:file_id>", methods=["DELETE"])
def delete_uploaded_file(file_id: int):
    if not is_valid_csrf_token():
        return build_error_response(
            "Security verification failed (invalid or missing CSRF token). Please refresh and try again.",
            403,
        )

    init_storage()
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            """
            SELECT id, batch_id, original_filename, relative_path
            FROM uploaded_files
            WHERE id = ?
            """,
            (file_id,),
        ).fetchone()

        if not row:
            return build_error_response("Uploaded file not found.", 404)

        file_path = resolve_upload_path(row["relative_path"])
        if file_path is not None and file_path.is_file():
            file_path.unlink()

        with conn:
            conn.execute("DELETE FROM uploaded_files WHERE id = ?", (file_id,))
            remaining = conn.execute(
                "SELECT COUNT(*) AS cnt FROM uploaded_files WHERE batch_id = ?",
                (row["batch_id"],),
            ).fetchone()["cnt"]
            batch_row = conn.execute(
                "SELECT website_url FROM upload_batches WHERE id = ?",
                (row["batch_id"],),
            ).fetchone()
            if remaining == 0 and (not batch_row or not batch_row["website_url"]):
                conn.execute("DELETE FROM upload_batches WHERE id = ?", (row["batch_id"],))
            else:
                upsert_report_for_batch(conn, row["batch_id"])

    cleanup_empty_batch_dir(row["batch_id"])
    message = f"Removed '{row['original_filename']}'."

    if wants_json():
        return jsonify(
            {
                "ok": True,
                "message": message,
                "deleted_file_id": file_id,
                "stats": get_dashboard_stats(),
            }
        )

    target = get_safe_redirect_endpoint(request.form.get("next"))
    return redirect(url_for(target))


@app.route("/uploads/batch/<batch_id>/delete", methods=["POST", "DELETE"])
def delete_upload_batch(batch_id: str):
    if not is_valid_csrf_token():
        return build_error_response(
            "Security verification failed (invalid or missing CSRF token). Please refresh and try again.",
            403,
        )

    if not BATCH_ID_RE.match(batch_id):
        return build_error_response("Invalid submission identifier.", 400)

    init_storage()
    with closing(get_db_connection()) as conn:
        batch_row = conn.execute(
            "SELECT id FROM upload_batches WHERE id = ?",
            (batch_id,),
        ).fetchone()
        if not batch_row:
            return build_error_response("Submission not found.", 404)

        file_rows = conn.execute(
            "SELECT relative_path FROM uploaded_files WHERE batch_id = ?",
            (batch_id,),
        ).fetchall()
        for file_row in file_rows:
            file_path = resolve_upload_path(file_row["relative_path"])
            if file_path is not None and file_path.is_file():
                file_path.unlink()

        with conn:
            conn.execute("DELETE FROM upload_batches WHERE id = ?", (batch_id,))

    cleanup_empty_batch_dir(batch_id)
    message = f"Deleted submission {batch_id[:8]} and its report."

    if wants_json():
        return jsonify(
            {
                "ok": True,
                "message": message,
                "deleted_batch_id": batch_id,
                "stats": get_dashboard_stats(),
            }
        )

    target = get_safe_redirect_endpoint(request.form.get("next"))
    return redirect(url_for(target))


@app.route("/api/stats", methods=["GET"])
def api_stats():
    return jsonify({"ok": True, "stats": get_dashboard_stats()})


@app.route("/api/uploads", methods=["GET"])
def list_uploads():
    return jsonify({"ok": True, "submissions": fetch_submissions()})


@app.route("/api/reports/<batch_id>", methods=["GET"])
def api_get_report(batch_id: str):
    report, _submission = fetch_report_by_batch_id(batch_id)
    if not report:
        return jsonify({"ok": False, "message": "Report not found."}), 404
    return jsonify({"ok": True, "report": report})


@app.errorhandler(413)
def handle_file_too_large(_error):
    limit = format_bytes(app.config["MAX_CONTENT_LENGTH"])
    return build_error_response(
        f"The total upload size exceeds the {limit} request limit. Please upload smaller files.",
        413,
    )


@app.errorhandler(404)
def handle_not_found(_error):
    if wants_json():
        return jsonify({"ok": False, "message": "Resource not found."}), 404
    return render_dashboard(status_code=404, errors=["The requested resource was not found."])


@app.errorhandler(HTTPException)
def handle_http_exception(error: HTTPException):
    if wants_json():
        return jsonify({"ok": False, "message": error.description}), error.code or 500
    return render_dashboard(
        status_code=error.code or 500,
        errors=[error.description or "Request could not be processed."],
    )


@app.errorhandler(500)
def handle_internal_error(_error):
    return build_error_response(
        "An unexpected server error occurred. Please try again.",
        500,
    )


init_storage()

if __name__ == "__main__":
    app.run(debug=True)
