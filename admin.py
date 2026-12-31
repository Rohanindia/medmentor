"""Administrator login and dashboard operations."""
import secrets
import sqlite3
import time

import bcrypt
from security import LIFETIMES, issue_token


def admin_login(settings, username, password):
    try:
        valid = bcrypt.checkpw(password.encode(), settings.admin_hash.encode())
    except ValueError:
        valid = False
    if not valid or username != settings.admin_name:
        return {"success": False, "message": "Invalid login details."}
    now = int(time.time())
    for sid, expiry in list(settings.admins.items()):
        if expiry <= now:
            settings.admins.pop(sid, None)
    sid = secrets.token_urlsafe(24)
    settings.admins[sid] = now + LIFETIMES["admin"]
    return {"success": True, "username": username,
            "token": issue_token(settings, "admin", username, sid)}


def _end_sessions(conn, student_id):
    conn.execute("UPDATE sessions SET is_active=0,logout_at=CURRENT_TIMESTAMP "
                 "WHERE student_id=? AND is_active=1", (student_id,))


# ── DB Helper ─────────────────────────────────────────────────────────────────
def _get_conn(db):
    """Return a SQLite connection with row_factory for dict-like rows."""
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_drug_check_table(conn):
    """Create DRUG_CHECK table if it doesn't exist yet (defensive)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS drug_checks (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER,
            drug_one   TEXT,
            drug_two   TEXT,
            result     TEXT,
            checked_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()


# ── Student Queries ───────────────────────────────────────────────────────────
def get_all_students(db) -> list[dict]:
    """Return all students with full details (password excluded)."""
    conn = _get_conn(db)
    try:
        rows = conn.execute("""
            SELECT id, full_name, email, college, course, tier,
                   created_at, is_active
            FROM students
            ORDER BY id DESC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def toggle_student_active(db, student_id: int) -> dict:
    """
    Flip the is_active flag for a student.
    Returns { success, is_active, message }.
    """
    conn = _get_conn(db)
    try:
        row = conn.execute(
            "SELECT is_active FROM students WHERE id=?", (student_id,)
        ).fetchone()
        if not row:
            return {"success": False, "message": "Student not found"}

        new_status = 0 if row["is_active"] else 1
        conn.execute(
            "UPDATE students SET is_active=? WHERE id=?", (new_status, student_id)
        )
        if not new_status:
            _end_sessions(conn, student_id)
        conn.commit()
        label = "activated" if new_status else "deactivated"
        return {"success": True, "is_active": bool(new_status),
                "message": f"Student {label} successfully"}
    finally:
        conn.close()


def delete_student(db, student_id: int) -> dict:
    """Permanently delete a student record."""
    conn = _get_conn(db)
    try:
        row = conn.execute(
            "SELECT id FROM students WHERE id=?", (student_id,)
        ).fetchone()
        if not row:
            return {"success": False, "message": "Student not found"}

        _end_sessions(conn, student_id)
        conn.execute("DELETE FROM students WHERE id=?", (student_id,))
        conn.commit()
        return {"success": True, "message": "Student deleted successfully"}
    finally:
        conn.close()


# ── Stats ─────────────────────────────────────────────────────────────────────
def get_admin_stats(db) -> dict:
    """
    Return aggregated dashboard statistics:
      - total, active, inactive student counts
      - registrations today and this calendar week
      - total drug interaction checks (if table exists)
    """
    conn = _get_conn(db)
    try:
        # Student counts
        total    = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        active   = conn.execute("SELECT COUNT(*) FROM students WHERE is_active=1").fetchone()[0]
        inactive = total - active

        # Today's registrations (SQLite DATE() uses UTC)
        today_count = conn.execute(
            "SELECT COUNT(*) FROM students WHERE DATE(created_at)=DATE('now')"
        ).fetchone()[0]

        # This week's registrations (Mon–Sun ISO week)
        week_count = conn.execute(
            "SELECT COUNT(*) FROM students WHERE strftime('%Y-%W', created_at)=strftime('%Y-%W', 'now')"
        ).fetchone()[0]

        # Drug-check count (optional table)
        _ensure_drug_check_table(conn)
        drug_checks = conn.execute("SELECT COUNT(*) FROM drug_checks").fetchone()[0]

        return {
            "total_students"      : total,
            "active_students"     : active,
            "inactive_students"   : inactive,
            "registrations_today" : today_count,
            "registrations_week"  : week_count,
            "drug_checks_total"   : drug_checks,
        }
    finally:
        conn.close()


def get_drug_checks(db) -> list[dict]:
    """Return all drug interaction check records."""
    conn = _get_conn(db)
    try:
        _ensure_drug_check_table(conn)
        rows = conn.execute(
            "SELECT * FROM drug_checks ORDER BY checked_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
