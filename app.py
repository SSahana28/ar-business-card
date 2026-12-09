"""Flask application for the Dynamic AR & WebAR Business Card System."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
import uuid
from typing import Any
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    render_template,
    request,
    session,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from backend.db import (
    BASE_DIR,
    generate_next_card_id,
    get_connection,
    get_db_path,
    init_db,
    insert_returning_id,
    serialize_card,
    using_postgres,
    utc_now_iso,
)
from backend.qr_utils import (
    THEME_PALETTES,
    generate_printable_card_bytes,
    generate_qr_bytes,
    generate_vcard,
)

UPLOAD_DIR = (
    "/tmp/ar_card_uploads"
    if os.environ.get("VERCEL")
    else os.path.join(BASE_DIR, "static", "uploads")
)
ALLOWED_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}
ALLOWED_VIDEO_EXTS = {"mp4", "webm"}
ALLOWED_TEMPLATES = set(THEME_PALETTES.keys())
VALID_EVENT_TYPES = {
    "scan",
    "view",
    "click_phone",
    "click_email",
    "click_website",
    "click_location",
    "click_linkedin",
    "click_github",
    "click_instagram",
    "click_vcard",
    "click_video",
    "click_portfolio",
    "unlock_success",
    "unlock_failed",
}
VALID_SOURCES = {"ar_camera", "qr", "manual_id", "direct", "offline_cache"}


def _load_or_create_secret_key() -> str:
    """Load SECRET_KEY from environment or persist a generated key locally."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    key_dir = "/tmp" if os.environ.get("VERCEL") else os.path.join(BASE_DIR, "data")
    key_path = os.path.join(key_dir, ".secret_key")
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    if os.path.exists(key_path):
        with open(key_path, "r", encoding="utf-8") as fh:
            key = fh.read().strip()
            if key:
                return key
    key = secrets.token_hex(32)
    with open(key_path, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = _load_or_create_secret_key()
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB upload cap

os.makedirs(UPLOAD_DIR, exist_ok=True)
init_db()
_pg_initialized = using_postgres()


@app.before_request
def ensure_db_ready() -> None:
    """Ensure SQLite or PostgreSQL schema and seed data exist."""
    global _pg_initialized
    if using_postgres():
        if not _pg_initialized:
            init_db()
            _pg_initialized = True
    elif not os.path.exists(get_db_path()):
        init_db()


@app.after_request
def apply_security_headers(response: Response) -> Response:
    """Attach standard browser security headers to every HTTP response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self)")
    return response


def _sanitize_url(raw: str | None, allow_local: bool = False) -> str:
    """Allow only safe http/https URLs (and optionally local /static/ paths)."""
    val = (raw or "").strip()
    if not val:
        return ""
    if allow_local and (
        val.startswith("/static/")
        or val.startswith("/media/")
        or re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=]+$", val)
    ):
        return val
    parsed = urlparse(val)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return val
    if not parsed.scheme and "." in val and not val.lower().startswith("javascript:"):
        return f"https://{val}"
    return ""


def _sanitize_portfolio(items: Any) -> list[dict[str, str]]:
    """Validate and normalize portfolio project entries."""
    if not isinstance(items, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in items[:8]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:80]
        if not title:
            continue
        cleaned.append(
            {
                "title": title,
                "description": str(item.get("description") or "").strip()[:240],
                "url": _sanitize_url(item.get("url")),
            }
        )
    return cleaned


def _current_user() -> dict[str, Any] | None:
    """Return the authenticated user dict for the active session, or None."""
    user_id = session.get("user_id")
    user_email = session.get("user_email")
    if not user_id:
        return None
    with get_connection() as conn:
        if user_email:
            row = conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ? AND email = ?",
                (user_id, user_email),
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT id, name, email, created_at FROM users WHERE email = ?",
                    (user_email,),
                ).fetchone()
        else:
            row = conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
    if not row:
        session.pop("user_id", None)
        session.pop("user_email", None)
        return None
    return dict(row)


def _get_card_row_or_404(card_id: str):
    """Fetch raw card row by case-insensitive card_id or abort with 404."""
    normalized = card_id.strip().upper()
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM cards WHERE UPPER(card_id) = ?", (normalized,)).fetchone()
    if row is None:
        abort(404, description=f"Card '{normalized}' not found.")
    return row


def _can_access_card(row) -> bool:
    """Return True if the card has no passcode, is owned by viewer, or is unlocked in session."""
    pass_hash = row["passcode_hash"] if "passcode_hash" in row.keys() else ""
    if not pass_hash:
        return True
    user_id = session.get("user_id")
    if user_id and user_id == row["user_id"]:
        return True
    unlocked = session.get("unlocked_cards") or []
    return row["card_id"].upper() in unlocked


def _serialize_for_viewer(row) -> dict[str, Any]:
    """Serialize card with private contact fields stripped when locked."""
    return serialize_card(row, include_private=_can_access_card(row))  # type: ignore[return-value]


def _get_card_or_404(card_id: str) -> dict[str, Any]:
    """Fetch a card by case-insensitive card_id or abort with 404."""
    return serialize_card(_get_card_row_or_404(card_id), include_private=True)  # type: ignore[return-value]


def _record_event(card_id: str, event_type: str, source: str = "direct") -> None:
    """Persist an analytics event if valid."""
    ev = event_type if event_type in VALID_EVENT_TYPES else "view"
    src = source if source in VALID_SOURCES else "direct"
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO analytics_events (card_id, event_type, source, created_at) VALUES (?, ?, ?, ?)",
            (card_id.upper(), ev, src, utc_now_iso()),
        )
        conn.commit()


def _card_target_url(card_id: str) -> str:
    """Build the canonical QR target URL for a card."""
    base = request.host_url.rstrip("/")
    return f"{base}/card/{card_id.upper()}?src=qr"


# ---------------------------------------------------------------------------
# Web Page Routes
# ---------------------------------------------------------------------------


@app.context_processor
def inject_current_user() -> dict[str, Any]:
    """Expose active individual account metadata to all templates."""
    return {"current_user": _current_user()}


@app.route("/")
def index_page() -> str:
    """Render the landing and account entry portal."""
    return render_template("index.html")


@app.route("/account")
def account_page() -> str:
    """Render the individual account profile & switcher page."""
    return render_template("account.html")


@app.route("/scanner")
def scanner_page() -> str:
    """Render the WebAR camera scanner and interactive 3D overlay."""
    return render_template("scanner.html")


@app.route("/studio")
def studio_page() -> str:
    """Render the card owner registration, builder, and analytics studio."""
    return render_template("studio.html")


@app.route("/card/<card_id>")
def card_viewer_page(card_id: str) -> str:
    """Render the interactive 3D/AR digital business card view (or security pass gate)."""
    row = _get_card_row_or_404(card_id)
    card = _serialize_for_viewer(row)
    src = request.args.get("src", "direct")
    _record_event(card["card_id"], "scan" if src in {"qr", "ar_camera"} else "view", src)
    return render_template("card.html", card=card)


@app.route("/health")
def health_check() -> Response:
    """Health check endpoint for cloud hosting and monitoring."""
    return jsonify({"status": "ok", "service": "ar-business-card", "time": utc_now_iso()})


@app.route("/robots.txt")
def robots_txt() -> Response:
    """Serve robots.txt for crawlers."""
    return Response("User-agent: *\nAllow: /\nDisallow: /api/\n", mimetype="text/plain")


# ---------------------------------------------------------------------------
# Authentication API
# ---------------------------------------------------------------------------


@app.route("/api/auth/me", methods=["GET"])
def api_auth_me() -> Response:
    """Return current session user or null."""
    return jsonify({"user": _current_user()})


@app.route("/api/auth/register", methods=["POST"])
def api_auth_register() -> tuple[Response, int] | Response:
    """Register a new card owner account."""
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:80]
    email = str(data.get("email") or "").strip().lower()[:120]
    password = str(data.get("password") or "")

    if not name or not email or "@" not in email:
        return jsonify({"error": "Valid name and email are required."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400

    with get_connection() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            return jsonify({"error": "An account with this email already exists."}), 409
        user_id = insert_returning_id(
            conn,
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (name, email, generate_password_hash(password), utc_now_iso()),
        )
        conn.commit()

    session.pop("unlocked_cards", None)
    session["user_id"] = user_id
    session["user_email"] = email
    return jsonify({"user": {"id": user_id, "name": name, "email": email}}), 201


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login() -> tuple[Response, int] | Response:
    """Sign in an existing card owner."""
    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": "Invalid email or password."}), 401

    session.pop("unlocked_cards", None)
    session["user_id"] = row["id"]
    session["user_email"] = row["email"]
    return jsonify({"user": {"id": row["id"], "name": row["name"], "email": row["email"]}})


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout() -> Response:
    """Clear current user session."""
    session.pop("user_id", None)
    session.pop("user_email", None)
    session.pop("unlocked_cards", None)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Cards CRUD & Lookup API
# ---------------------------------------------------------------------------


@app.route("/api/cards", methods=["GET"])
def api_list_cards() -> Response:
    """List public showcase cards, or cards owned by the authenticated user if ?mine=1."""
    mine = request.args.get("mine") == "1"
    user = _current_user()

    with get_connection() as conn:
        if mine:
            if not user:
                return jsonify({"cards": []})
            rows = conn.execute(
                "SELECT * FROM cards WHERE user_id = ? ORDER BY updated_at DESC",
                (user["id"],),
            ).fetchall()
            cards = [serialize_card(r, include_private=True) for r in rows]
        else:
            rows = conn.execute(
                "SELECT * FROM cards WHERE is_public = 1 ORDER BY id ASC"
            ).fetchall()
            cards = [_serialize_for_viewer(r) for r in rows]

    return jsonify({"cards": cards})


@app.route("/api/cards/lookup", methods=["GET"])
def api_lookup_card() -> tuple[Response, int] | Response:
    """Resolve a scanned QR URL or typed Card ID (e.g. 'AR101' or '.../card/AR101') to a card."""
    raw = (request.args.get("q") or "").strip()
    if not raw:
        return jsonify({"error": "Query parameter 'q' is required."}), 400

    # Extract card ID if a full URL was scanned
    match = re.search(r"(?:^|/card/)([A-Za-z0-9_-]{3,20})(?:[/?#]|$)", raw)
    candidate = match.group(1).upper() if match else raw.upper()

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM cards WHERE UPPER(card_id) = ?",
            (candidate,),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM cards WHERE LOWER(name) LIKE ? AND is_public = 1 LIMIT 1",
                (f"%{raw.lower()}%",),
            ).fetchone()

    if row is None:
        return jsonify({"error": f"No business card found matching '{raw}'."}), 404

    return jsonify({"card": _serialize_for_viewer(row)})


@app.route("/api/cards/<card_id>", methods=["GET"])
def api_get_card(card_id: str) -> Response:
    """Return JSON metadata for a card (private fields masked when passcode-locked)."""
    row = _get_card_row_or_404(card_id)
    return jsonify({"card": _serialize_for_viewer(row)})


@app.route("/api/cards/<card_id>/unlock", methods=["POST"])
def api_unlock_card(card_id: str) -> tuple[Response, int] | Response:
    """Verify the card's security passcode and unlock private fields for this session."""
    row = _get_card_row_or_404(card_id)
    pass_hash = row["passcode_hash"] if "passcode_hash" in row.keys() else ""
    cid = row["card_id"].upper()

    if not pass_hash:
        return jsonify({"card": serialize_card(row, include_private=True)})

    # Simple per-session brute-force cooldown (max 5 failed attempts per 60s)
    attempts = session.get("unlock_attempts") or {}
    entry = attempts.get(cid, {"count": 0, "until": 0})
    now_ts = int(time.time())
    if entry.get("until", 0) > now_ts:
        wait_sec = entry["until"] - now_ts
        return jsonify({"error": f"Too many wrong attempts. Try again in {wait_sec}s."}), 429

    data = request.get_json(silent=True) or {}
    passcode = str(data.get("passcode") or "").strip()
    source = str(data.get("source") or "direct")

    if not passcode or not check_password_hash(pass_hash, passcode):
        count = int(entry.get("count", 0)) + 1
        until = now_ts + 60 if count >= 5 else 0
        attempts[cid] = {"count": 0 if count >= 5 else count, "until": until}
        session["unlock_attempts"] = attempts
        _record_event(cid, "unlock_failed", source)
        return jsonify({"error": "Invalid security passcode."}), 401

    attempts.pop(cid, None)
    session["unlock_attempts"] = attempts
    unlocked = list(session.get("unlocked_cards") or [])
    if cid not in unlocked:
        unlocked.append(cid)
    session["unlocked_cards"] = unlocked
    _record_event(cid, "unlock_success", source)
    return jsonify({"card": serialize_card(row, include_private=True)})


@app.route("/api/cards", methods=["POST"])
def api_create_card() -> tuple[Response, int] | Response:
    """Create a new dynamic AR business card for the authenticated owner."""
    user = _current_user()
    if not user:
        return jsonify({"error": "Please sign in or register first to create a card."}), 401

    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        return jsonify({"error": "Full name is required."}), 400

    template = str(data.get("template") or "cyber-dark")
    if template not in ALLOWED_TEMPLATES:
        template = "cyber-dark"

    require_passcode = bool(data.get("require_passcode", True))
    raw_passcode = str(data.get("passcode") or "").strip()
    if require_passcode:
        if len(raw_passcode) < 4:
            return jsonify({"error": "Security passcode must be at least 4 characters."}), 400
        passcode_hash = generate_password_hash(raw_passcode)
    else:
        passcode_hash = ""

    now = utc_now_iso()
    with get_connection() as conn:
        card_id = generate_next_card_id(conn)
        conn.execute(
            """
            INSERT INTO cards (
                card_id, user_id, name, designation, company, phone, email,
                website, location, linkedin, github, instagram, bio,
                avatar_url, video_url, portfolio_json, template, is_public,
                passcode_hash, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                card_id,
                user["id"],
                name,
                str(data.get("designation") or "").strip()[:80],
                str(data.get("company") or "").strip()[:80],
                str(data.get("phone") or "").strip()[:40],
                str(data.get("email") or "").strip()[:120],
                _sanitize_url(data.get("website")),
                str(data.get("location") or "").strip()[:120],
                _sanitize_url(data.get("linkedin")),
                _sanitize_url(data.get("github")),
                _sanitize_url(data.get("instagram")),
                str(data.get("bio") or "").strip()[:400],
                _sanitize_url(data.get("avatar_url"), allow_local=True),
                _sanitize_url(data.get("video_url"), allow_local=True),
                json.dumps(_sanitize_portfolio(data.get("portfolio"))),
                template,
                1 if data.get("is_public", True) else 0,
                passcode_hash,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM cards WHERE card_id = ?", (card_id,)).fetchone()

    return jsonify({"card": serialize_card(row)}), 201


@app.route("/api/cards/<card_id>", methods=["PUT"])
def api_update_card(card_id: str) -> tuple[Response, int] | Response:
    """Update an existing card owned by the signed-in user."""
    user = _current_user()
    if not user:
        return jsonify({"error": "Authentication required."}), 401

    raw_row = _get_card_row_or_404(card_id)
    card = serialize_card(raw_row, include_private=True)
    if card["user_id"] != user["id"]:
        return jsonify({"error": "You can only edit cards you own."}), 403

    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or card["name"]).strip()[:80]
    if not name:
        return jsonify({"error": "Full name cannot be empty."}), 400

    template = str(data.get("template") or card["template"])
    if template not in ALLOWED_TEMPLATES:
        template = card["template"]

    existing_hash = raw_row["passcode_hash"] or ""
    require_passcode = data.get("require_passcode", bool(existing_hash))
    raw_passcode = str(data.get("passcode") or "").strip()
    if require_passcode:
        if raw_passcode:
            if len(raw_passcode) < 4:
                return jsonify({"error": "Security passcode must be at least 4 characters."}), 400
            passcode_hash = generate_password_hash(raw_passcode)
        elif existing_hash:
            passcode_hash = existing_hash
        else:
            return jsonify({"error": "Enter a security passcode (min 4 characters) to enable protection."}), 400
    else:
        passcode_hash = ""

    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cards SET
                name = ?, designation = ?, company = ?, phone = ?, email = ?,
                website = ?, location = ?, linkedin = ?, github = ?, instagram = ?,
                bio = ?, avatar_url = ?, video_url = ?, portfolio_json = ?,
                template = ?, is_public = ?, passcode_hash = ?, updated_at = ?
            WHERE card_id = ?
            """,
            (
                name,
                str(data.get("designation", card["designation"])).strip()[:80],
                str(data.get("company", card["company"])).strip()[:80],
                str(data.get("phone", card["phone"])).strip()[:40],
                str(data.get("email", card["email"])).strip()[:120],
                _sanitize_url(data.get("website", card["website"])),
                str(data.get("location", card["location"])).strip()[:120],
                _sanitize_url(data.get("linkedin", card["linkedin"])),
                _sanitize_url(data.get("github", card["github"])),
                _sanitize_url(data.get("instagram", card["instagram"])),
                str(data.get("bio", card["bio"])).strip()[:400],
                _sanitize_url(data.get("avatar_url", card["avatar_url"]), allow_local=True),
                _sanitize_url(data.get("video_url", card["video_url"]), allow_local=True),
                json.dumps(
                    _sanitize_portfolio(data["portfolio"])
                    if "portfolio" in data
                    else card["portfolio"]
                ),
                template,
                1 if data.get("is_public", card["is_public"]) else 0,
                passcode_hash,
                utc_now_iso(),
                card["card_id"],
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM cards WHERE card_id = ?", (card["card_id"],)).fetchone()

    return jsonify({"card": serialize_card(row)})


@app.route("/api/cards/<card_id>", methods=["DELETE"])
def api_delete_card(card_id: str) -> tuple[Response, int] | Response:
    """Delete a business card owned by the signed-in user."""
    user = _current_user()
    if not user:
        return jsonify({"error": "Authentication required."}), 401

    card = _get_card_or_404(card_id)
    if card["user_id"] != user["id"]:
        return jsonify({"error": "You can only delete cards you own."}), 403

    with get_connection() as conn:
        conn.execute("DELETE FROM cards WHERE card_id = ?", (card["card_id"],))
        conn.execute("DELETE FROM analytics_events WHERE card_id = ?", (card["card_id"],))
        conn.commit()

    return jsonify({"deleted": card["card_id"]})


# ---------------------------------------------------------------------------
# Media Upload, QR, Printable Card, vCard & Analytics API
# ---------------------------------------------------------------------------


@app.route("/api/upload", methods=["POST"])
def api_upload_media() -> tuple[Response, int] | Response:
    """Upload a profile photo or intro video for the signed-in owner."""
    user = _current_user()
    if not user:
        return jsonify({"error": "Sign in to upload media."}), 401

    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"error": "No file selected."}), 400

    safe_name = secure_filename(file.filename)
    ext = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if ext not in ALLOWED_IMAGE_EXTS and ext not in ALLOWED_VIDEO_EXTS:
        return jsonify({"error": "Unsupported file type. Allowed: png, jpg, webp, gif, mp4, webm."}), 400

    media_type = "video" if ext in ALLOWED_VIDEO_EXTS else "image"
    if os.environ.get("VERCEL") and media_type == "image":
        raw_bytes = file.read()
        if len(raw_bytes) <= 900 * 1024:
            mime_ext = "jpeg" if ext == "jpg" else ext
            encoded = base64.b64encode(raw_bytes).decode("ascii")
            return jsonify({"url": f"data:image/{mime_ext};base64,{encoded}", "type": "image"}), 201

    unique_name = f"{uuid.uuid4().hex}.{ext}"
    dest = os.path.join(UPLOAD_DIR, unique_name)
    file.save(dest)
    url_prefix = "/media" if os.environ.get("VERCEL") else "/static/uploads"
    return jsonify({"url": f"{url_prefix}/{unique_name}", "type": media_type}), 201


@app.route("/media/<path:filename>")
def serve_uploaded_media(filename: str) -> Response:
    """Serve uploaded media stored in UPLOAD_DIR (used on serverless /tmp)."""
    from flask import send_from_directory
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/api/cards/<card_id>/qr.png", methods=["GET"])
def api_card_qr(card_id: str) -> Response:
    """Return QR code PNG linking directly to the AR card viewer."""
    card = _get_card_or_404(card_id)
    png_bytes = generate_qr_bytes(_card_target_url(card["card_id"]))
    return Response(png_bytes, mimetype="image/png")


@app.route("/api/cards/<card_id>/printable.png", methods=["GET"])
def api_printable_card(card_id: str) -> Response:
    """Return high-resolution printable AR business card PNG with fiducial markers + QR."""
    row = _get_card_row_or_404(card_id)
    card = _serialize_for_viewer(row)
    png_bytes = generate_printable_card_bytes(card, _card_target_url(card["card_id"]))
    headers = {}
    if request.args.get("download") == "1":
        headers["Content-Disposition"] = f'attachment; filename="{card["card_id"]}_AR_Card.png"'
    return Response(png_bytes, mimetype="image/png", headers=headers)


@app.route("/api/cards/<card_id>/vcard", methods=["GET"])
def api_card_vcard(card_id: str) -> tuple[Response, int] | Response:
    """Return contact vCard 3.0 payload only when the card is unlocked."""
    row = _get_card_row_or_404(card_id)
    if not _can_access_card(row):
        return jsonify({"error": "Security passcode required before accessing contact details."}), 403
    card = serialize_card(row, include_private=True)
    _record_event(card["card_id"], "click_vcard", request.args.get("src", "direct"))
    vcf = generate_vcard(card)
    headers = {}
    if request.args.get("download") == "1":
        safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", card["name"]).strip("_") or card["card_id"]
        headers["Content-Disposition"] = f'attachment; filename="{safe_slug}.vcf"'
    return Response(vcf, mimetype="text/vcard; charset=utf-8", headers=headers)


@app.route("/api/cards/<card_id>/events", methods=["POST"])
def api_record_event(card_id: str) -> Response:
    """Record a scan or button-interaction analytics event."""
    card = _get_card_or_404(card_id)
    data = request.get_json(silent=True) or {}
    event_type = str(data.get("event_type") or "view")
    source = str(data.get("source") or "direct")
    _record_event(card["card_id"], event_type, source)
    return jsonify({"ok": True})


@app.route("/api/cards/<card_id>/analytics", methods=["GET"])
def api_card_analytics(card_id: str) -> Response:
    """Return scan and interaction analytics summary for a card."""
    card = _get_card_or_404(card_id)
    with get_connection() as conn:
        event_rows = conn.execute(
            """
            SELECT event_type, COUNT(*) AS cnt
            FROM analytics_events
            WHERE card_id = ?
            GROUP BY event_type
            """,
            (card["card_id"],),
        ).fetchall()
        source_rows = conn.execute(
            """
            SELECT source, COUNT(*) AS cnt
            FROM analytics_events
            WHERE card_id = ?
            GROUP BY source
            """,
            (card["card_id"],),
        ).fetchall()
        recent_rows = conn.execute(
            """
            SELECT event_type, source, created_at
            FROM analytics_events
            WHERE card_id = ?
            ORDER BY id DESC
            LIMIT 15
            """,
            (card["card_id"],),
        ).fetchall()

    by_event = {r["event_type"]: r["cnt"] for r in event_rows}
    by_source = {r["source"]: r["cnt"] for r in source_rows}
    total_scans = by_event.get("scan", 0) + by_event.get("view", 0)
    total_clicks = sum(v for k, v in by_event.items() if k.startswith("click_"))

    return jsonify(
        {
            "card_id": card["card_id"],
            "total_scans": total_scans,
            "total_clicks": total_clicks,
            "by_event": by_event,
            "by_source": by_source,
            "recent": [dict(r) for r in recent_rows],
        }
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    app.run(host="0.0.0.0", port=port, debug=False)
