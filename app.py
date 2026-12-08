"""Flask application for the Dynamic AR & WebAR Business Card System."""

from __future__ import annotations

import json
import os
import re
import secrets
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
    init_db,
    serialize_card,
    utc_now_iso,
)
from backend.qr_utils import (
    THEME_PALETTES,
    generate_printable_card_bytes,
    generate_qr_bytes,
    generate_vcard,
)

UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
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
}
VALID_SOURCES = {"ar_camera", "qr", "manual_id", "direct", "offline_cache"}


def _load_or_create_secret_key() -> str:
    """Load SECRET_KEY from environment or persist a generated key locally."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    key_path = os.path.join(BASE_DIR, "data", ".secret_key")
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
    if allow_local and val.startswith("/static/"):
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
    if not user_id:
        return None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, email, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def _get_card_or_404(card_id: str) -> dict[str, Any]:
    """Fetch a card by case-insensitive card_id or abort with 404."""
    normalized = card_id.strip().upper()
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM cards WHERE UPPER(card_id) = ?", (normalized,)).fetchone()
    card = serialize_card(row)
    if card is None:
        abort(404, description=f"Card '{normalized}' not found.")
    return card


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


@app.route("/")
def index_page() -> str:
    """Render the landing and live project hub page."""
    return render_template("index.html")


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
    """Render the interactive 3D/AR digital business card view."""
    card = _get_card_or_404(card_id)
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
        cur = conn.execute(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (name, email, generate_password_hash(password), utc_now_iso()),
        )
        conn.commit()
        user_id = cur.lastrowid

    session["user_id"] = user_id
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

    session["user_id"] = row["id"]
    return jsonify({"user": {"id": row["id"], "name": row["name"], "email": row["email"]}})


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout() -> Response:
    """Clear current user session."""
    session.pop("user_id", None)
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
        else:
            rows = conn.execute(
                "SELECT * FROM cards WHERE is_public = 1 ORDER BY id ASC"
            ).fetchall()

    cards = [serialize_card(r) for r in rows]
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

    return jsonify({"card": serialize_card(row)})


@app.route("/api/cards/<card_id>", methods=["GET"])
def api_get_card(card_id: str) -> Response:
    """Return full JSON metadata for a single business card."""
    card = _get_card_or_404(card_id)
    return jsonify({"card": card})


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

    now = utc_now_iso()
    with get_connection() as conn:
        card_id = generate_next_card_id(conn)
        conn.execute(
            """
            INSERT INTO cards (
                card_id, user_id, name, designation, company, phone, email,
                website, location, linkedin, github, instagram, bio,
                avatar_url, video_url, portfolio_json, template, is_public,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

    card = _get_card_or_404(card_id)
    if card["user_id"] != user["id"]:
        return jsonify({"error": "You can only edit cards you own."}), 403

    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or card["name"]).strip()[:80]
    if not name:
        return jsonify({"error": "Full name cannot be empty."}), 400

    template = str(data.get("template") or card["template"])
    if template not in ALLOWED_TEMPLATES:
        template = card["template"]

    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cards SET
                name = ?, designation = ?, company = ?, phone = ?, email = ?,
                website = ?, location = ?, linkedin = ?, github = ?, instagram = ?,
                bio = ?, avatar_url = ?, video_url = ?, portfolio_json = ?,
                template = ?, is_public = ?, updated_at = ?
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

    unique_name = f"{uuid.uuid4().hex}.{ext}"
    dest = os.path.join(UPLOAD_DIR, unique_name)
    file.save(dest)
    media_type = "video" if ext in ALLOWED_VIDEO_EXTS else "image"
    return jsonify({"url": f"/static/uploads/{unique_name}", "type": media_type}), 201


@app.route("/api/cards/<card_id>/qr.png", methods=["GET"])
def api_card_qr(card_id: str) -> Response:
    """Return QR code PNG linking directly to the AR card viewer."""
    card = _get_card_or_404(card_id)
    png_bytes = generate_qr_bytes(_card_target_url(card["card_id"]))
    return Response(png_bytes, mimetype="image/png")


@app.route("/api/cards/<card_id>/printable.png", methods=["GET"])
def api_printable_card(card_id: str) -> Response:
    """Return high-resolution printable AR business card PNG with fiducial markers + QR."""
    card = _get_card_or_404(card_id)
    png_bytes = generate_printable_card_bytes(card, _card_target_url(card["card_id"]))
    headers = {}
    if request.args.get("download") == "1":
        headers["Content-Disposition"] = f'attachment; filename="{card["card_id"]}_AR_Card.png"'
    return Response(png_bytes, mimetype="image/png", headers=headers)


@app.route("/api/cards/<card_id>/vcard", methods=["GET"])
def api_card_vcard(card_id: str) -> Response:
    """Return contact vCard 3.0 payload (and optional download if requested)."""
    card = _get_card_or_404(card_id)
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
