"""SQLite database layer and demo data seeding for AR Business Card."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "data", "ar_cards.db")


def get_db_path() -> str:
    """Return the configured SQLite database file path."""
    if os.environ.get("DATABASE_PATH"):
        return os.environ["DATABASE_PATH"]
    if os.environ.get("VERCEL"):
        return "/tmp/ar_cards.db"
    return DEFAULT_DB_PATH


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection and guarantee it is closed on exit."""
    db_path = get_db_path()
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def serialize_card(row: sqlite3.Row | None, include_private: bool = True) -> dict[str, Any] | None:
    """Convert a card database row to a JSON-serializable dictionary."""
    if row is None:
        return None
    try:
        portfolio = json.loads(row["portfolio_json"] or "[]")
        if not isinstance(portfolio, list):
            portfolio = []
    except json.JSONDecodeError:
        portfolio = []

    is_protected = bool(row["passcode_hash"]) if "passcode_hash" in row.keys() else False
    if not include_private:
        return {
            "id": row["id"],
            "card_id": row["card_id"],
            "user_id": row["user_id"],
            "name": row["name"],
            "designation": row["designation"],
            "company": row["company"],
            "phone": "",
            "email": "",
            "website": "",
            "location": "",
            "linkedin": "",
            "github": "",
            "instagram": "",
            "bio": "",
            "avatar_url": "",
            "video_url": "",
            "portfolio": [],
            "template": row["template"],
            "is_public": bool(row["is_public"]),
            "is_protected": is_protected,
            "locked": True,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    return {
        "id": row["id"],
        "card_id": row["card_id"],
        "user_id": row["user_id"],
        "name": row["name"],
        "designation": row["designation"],
        "company": row["company"],
        "phone": row["phone"],
        "email": row["email"],
        "website": row["website"],
        "location": row["location"],
        "linkedin": row["linkedin"],
        "github": row["github"],
        "instagram": row["instagram"],
        "bio": row["bio"],
        "avatar_url": row["avatar_url"],
        "video_url": row["video_url"],
        "portfolio": portfolio,
        "template": row["template"],
        "is_public": bool(row["is_public"]),
        "is_protected": is_protected,
        "locked": False,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def generate_next_card_id(conn: sqlite3.Connection) -> str:
    """Generate the next sequential card identifier (e.g. AR104)."""
    rows = conn.execute("SELECT card_id FROM cards").fetchall()
    max_num = 100
    for r in rows:
        match = re.fullmatch(r"AR(\d+)", str(r["card_id"]).upper())
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"AR{max_num + 1}"


def init_db() -> None:
    """Create database tables, indexes, and initial demo seed records."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id TEXT UNIQUE NOT NULL,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                designation TEXT DEFAULT '',
                company TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                website TEXT DEFAULT '',
                location TEXT DEFAULT '',
                linkedin TEXT DEFAULT '',
                github TEXT DEFAULT '',
                instagram TEXT DEFAULT '',
                bio TEXT DEFAULT '',
                avatar_url TEXT DEFAULT '',
                video_url TEXT DEFAULT '',
                portfolio_json TEXT DEFAULT '[]',
                template TEXT DEFAULT 'cyber-dark',
                is_public INTEGER DEFAULT 1,
                passcode_hash TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_cards_card_id ON cards(card_id);
            CREATE INDEX IF NOT EXISTS idx_cards_user_id ON cards(user_id);

            CREATE TABLE IF NOT EXISTS analytics_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                source TEXT DEFAULT 'direct',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_analytics_card_id ON analytics_events(card_id);
            """
        )

        # Safe migration for existing databases created prior to passcode_hash
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(cards)").fetchall()}
        if "passcode_hash" not in cols:
            conn.execute("ALTER TABLE cards ADD COLUMN passcode_hash TEXT DEFAULT ''")

        existing_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
        if existing_users == 0:
            _seed_demo_data(conn)
        else:
            _migrate_shared_demo_to_individual(conn)


def _migrate_shared_demo_to_individual(conn: sqlite3.Connection) -> None:
    """Split legacy shared demo@arcard.local cards into individual owner accounts."""
    legacy = conn.execute("SELECT id FROM users WHERE email = 'demo@arcard.local'").fetchone()
    if not legacy:
        return
    now = utc_now_iso()
    mapping = [
        ("AR101", "Rahul Kumar", "rahul@abctech.example", "rahul123"),
        ("AR102", "Priya Sharma", "priya@xyzsolutions.example", "priya123"),
        ("AR103", "Kiran Rao", "kiran@digitalworld.example", "kiran123"),
    ]
    for card_id, name, email, pw in mapping:
        row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if not row:
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (name, email, generate_password_hash(pw), now),
            )
            uid = cur.lastrowid
        else:
            uid = row["id"]
        conn.execute(
            "UPDATE cards SET user_id = ? WHERE card_id = ? AND user_id = ?",
            (uid, card_id, legacy["id"]),
        )


def _seed_demo_data(conn: sqlite3.Connection) -> None:
    """Populate separate individual accounts, their business cards, and analytics."""
    now = utc_now_iso()
    individual_accounts = [
        ("AR101", "Rahul Kumar", "rahul@abctech.example", "rahul123"),
        ("AR102", "Priya Sharma", "priya@xyzsolutions.example", "priya123"),
        ("AR103", "Kiran Rao", "kiran@digitalworld.example", "kiran123"),
    ]
    owner_ids: dict[str, int] = {}
    for card_id, name, email, pw in individual_accounts:
        cur = conn.execute(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (name, email, generate_password_hash(pw), now),
        )
        owner_ids[card_id] = cur.lastrowid  # type: ignore[assignment]

    demo_cards = [
        {
            "card_id": "AR101",
            "name": "Rahul Kumar",
            "designation": "Senior Software Developer",
            "company": "ABC Technologies",
            "phone": "+91 9876543210",
            "email": "rahul.kumar@abctech.example",
            "website": "https://github.com",
            "location": "Bengaluru, Karnataka, India",
            "linkedin": "https://www.linkedin.com",
            "github": "https://github.com",
            "instagram": "https://www.instagram.com",
            "bio": "Full-stack & AR systems engineer building scalable cloud APIs and interactive mobile experiences.",
            "avatar_url": "",
            "video_url": "",
            "portfolio": [
                {
                    "title": "Dynamic AR Networking Engine",
                    "description": "WebAR + Flask platform linking printed cards to live cloud profiles.",
                    "url": "https://github.com",
                },
                {
                    "title": "Real-Time Telemetry Gateway",
                    "description": "Low-latency WebSocket dashboard handling 50k+ concurrent events.",
                    "url": "https://github.com",
                },
            ],
            "template": "cyber-dark",
        },
        {
            "card_id": "AR102",
            "name": "Priya Sharma",
            "designation": "Lead Product Designer",
            "company": "XYZ Solutions",
            "phone": "+91 9876543211",
            "email": "priya.sharma@xyzsolutions.example",
            "website": "https://dribbble.com",
            "location": "Hyderabad, Telangana, India",
            "linkedin": "https://www.linkedin.com",
            "github": "",
            "instagram": "https://www.instagram.com",
            "bio": "Designing spatial 3D interfaces, design systems, and human-centered augmented reality products.",
            "avatar_url": "",
            "video_url": "",
            "portfolio": [
                {
                    "title": "Spatial Commerce UI Kit",
                    "description": "Interactive 3D product preview components for mobile & WebAR.",
                    "url": "https://dribbble.com",
                },
                {
                    "title": "FinTech Mobile Redesign",
                    "description": "Reduced onboarding drop-off by 38% across Android & iOS.",
                    "url": "https://dribbble.com",
                },
            ],
            "template": "glass-emerald",
        },
        {
            "card_id": "AR103",
            "name": "Kiran Rao",
            "designation": "Cloud & Embedded Architect",
            "company": "Digital World Systems",
            "phone": "+91 9876543212",
            "email": "kiran.rao@digitalworld.example",
            "website": "https://cloud.google.com",
            "location": "Pune, Maharashtra, India",
            "linkedin": "https://www.linkedin.com",
            "github": "https://github.com",
            "instagram": "",
            "bio": "Building resilient edge-to-cloud architectures, IoT gateways, and containerized microservices.",
            "avatar_url": "",
            "video_url": "",
            "portfolio": [
                {
                    "title": "Edge Vision Pipeline",
                    "description": "Containerized camera inference & telemetry sync at sub-80ms latency.",
                    "url": "https://github.com",
                }
            ],
            "template": "royal-gold",
        },
    ]

    demo_pass_hash = generate_password_hash("1234")
    for card in demo_cards:
        conn.execute(
            """
            INSERT INTO cards (
                card_id, user_id, name, designation, company, phone, email,
                website, location, linkedin, github, instagram, bio,
                avatar_url, video_url, portfolio_json, template, is_public,
                passcode_hash, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                card["card_id"],
                owner_ids[card["card_id"]],
                card["name"],
                card["designation"],
                card["company"],
                card["phone"],
                card["email"],
                card["website"],
                card["location"],
                card["linkedin"],
                card["github"],
                card["instagram"],
                card["bio"],
                card["avatar_url"],
                card["video_url"],
                json.dumps(card["portfolio"]),
                card["template"],
                demo_pass_hash,
                now,
                now,
            ),
        )

    base_time = datetime.now(timezone.utc)
    seed_events = [
        ("AR101", "scan", "ar_camera", 12),
        ("AR101", "scan", "qr", 8),
        ("AR101", "view", "direct", 15),
        ("AR101", "click_phone", "ar_camera", 4),
        ("AR101", "click_linkedin", "qr", 6),
        ("AR101", "click_vcard", "ar_camera", 5),
        ("AR102", "scan", "ar_camera", 9),
        ("AR102", "view", "qr", 11),
        ("AR102", "click_email", "qr", 3),
        ("AR102", "click_portfolio", "ar_camera", 5),
        ("AR103", "scan", "manual_id", 6),
        ("AR103", "click_github", "direct", 4),
    ]
    for card_id, ev_type, source, count in seed_events:
        for i in range(count):
            ts = (base_time - timedelta(hours=(i * 3 + 1))).isoformat()
            conn.execute(
                "INSERT INTO analytics_events (card_id, event_type, source, created_at) VALUES (?, ?, ?, ?)",
                (card_id, ev_type, source, ts),
            )
    conn.commit()
