"""Accounts (Category A1). Passwords are stored as salted hashes (werkzeug.security)."""
from __future__ import annotations

import re
import sqlite3
from typing import Any, Dict, Optional

from werkzeug.security import check_password_hash, generate_password_hash

from backend.services.errors import Conflict, NotFound, Unauthorized

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
MIN_PASSWORD = 6


def public_user(row: sqlite3.Row) -> Dict[str, Any]:
    return {"id": row["id"], "username": row["username"], "club_name": row["club_name"],
            "budget": round(row["budget"], 1)}


def register(conn: sqlite3.Connection, username: str, password: str, club_name: str) -> Dict[str, Any]:
    username = (username or "").strip()
    club_name = (club_name or "").strip()
    if not USERNAME_RE.match(username):
        raise ValueError("Username must be 3-20 letters, numbers or underscores")
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    if not 2 <= len(club_name) <= 30:
        raise ValueError("Club name must be 2-30 characters")
    if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        raise Conflict("That username is taken")
    cur = conn.execute("INSERT INTO users(username, password_hash, club_name) VALUES (?, ?, ?)",
                       (username, generate_password_hash(password), club_name))
    conn.execute("INSERT INTO notifications(user_id, kind, text, link) VALUES (?, 'welcome', ?, 'squad.html')",
                 (cur.lastrowid, f"Welcome, {username}! You have 100.0M to build {club_name}'s squad."))
    conn.commit()
    return get_user(conn, cur.lastrowid)


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM users WHERE username = ?", ((username or "").strip(),)).fetchone()
    if row is None or not check_password_hash(row["password_hash"], password or ""):
        raise Unauthorized("Wrong username or password")
    return public_user(row)


def get_user(conn: sqlite3.Connection, user_id: Optional[int]) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone() if user_id else None
    if row is None:
        raise NotFound("User not found")
    return public_user(row)
