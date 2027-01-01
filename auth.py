"""SQLite-backed student accounts. Database initialization is explicit."""
from contextlib import contextmanager
import sqlite3

import bcrypt
from colleges import validate_college_email
from security import issue_token


@contextmanager
def connection(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# ── Allowed Courses ───────────────────────────────────────────────────────────
ALLOWED_COURSES = [
    "MBBS",
    "MD",
    "MS",
    "BDS",
    "MDS",
    "BAMS",
    "BHMS",
    "B.Pharm",
    "M.Pharm",
    "B.Sc Nursing",
    "M.Sc Nursing",
    "BPT",
    "MPT",
    "BMLT",
    "B.Sc Medical",
    "Other Medical Course"
]


def init_db(db):
    with connection(db) as conn:
        # Keep schema inspection and any required upgrades in one transaction.
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name   TEXT    NOT NULL,
                email       TEXT    UNIQUE NOT NULL,
                password    TEXT    NOT NULL,
                college     TEXT    NOT NULL,
                course      TEXT    NOT NULL,
                tier        INTEGER DEFAULT 3,
                created_at  TEXT    DEFAULT CURRENT_TIMESTAMP,
                is_active   INTEGER DEFAULT 1
            )
        """)
        if "tier" not in {row["name"] for row in cursor.execute("PRAGMA table_info(students)")}:
            cursor.execute("ALTER TABLE students ADD COLUMN tier INTEGER DEFAULT 3")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id  INTEGER NOT NULL,
                email       TEXT    NOT NULL,
                full_name   TEXT    NOT NULL,
                login_at    TEXT    DEFAULT CURRENT_TIMESTAMP,
                logout_at   TEXT,
                is_active   INTEGER DEFAULT 1,
                FOREIGN KEY(student_id) REFERENCES students(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS terms_acceptance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                email TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                ip_address TEXT
            )
        """)
        if "student_id" not in {row["name"] for row in conn.execute("PRAGMA table_info(terms_acceptance)")}:
            # Email alone cannot identify the accepting account after deletion.
            # Keep those records intact and leave their owner NULL permanently.
            conn.execute("ALTER TABLE terms_acceptance ADD COLUMN student_id INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS terms_by_student ON terms_acceptance(student_id)")


def _start_session(conn, settings, row):
    sid = conn.execute(
        "INSERT INTO sessions (student_id, email, full_name) VALUES (?,?,?)",
        (row["id"], row["email"], row["full_name"]),
    ).lastrowid
    token = issue_token(settings, "student", row["id"], sid)
    student = {k: row[k] for k in ("email", "college", "course", "tier")}
    student["name"] = row["full_name"]
    return {"success": True, "message": "Signed in successfully.", "token": token,
            "session_id": sid, "student": student}


def register_student(settings, full_name, email, password, college, course):
    """Register a new medical student."""

    # Validate inputs
    if not all([full_name, email, password, college, course]):
        return {"success": False, "message": "All fields are required."}

    if len(full_name.strip()) < 2:
        return {"success": False, "message": "Please enter your full name."}

    if len(password) < 6:
        return {"success": False, "message": "Password must be at least 6 characters."}

    if len(password.encode()) > 72:
        return {"success": False, "message": "Password exceeds the supported length."}
    # Validate email
    result = validate_college_email(email)
    if not result["valid"]:
        return {"success": False, "message": result["reason"]}

    college_verified_name = result["college"]
    college_tier = result["tier"]

    # Validate course
    if course not in ALLOWED_COURSES:
        return {"success": False, "message": "Please select a valid medical course."}

    # Hash password
    hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())

    try:
        with connection(settings.db) as conn:
            student_id = conn.execute(
                "INSERT INTO students (full_name,email,password,college,course,tier) VALUES (?,?,?,?,?,?)",
                (full_name.strip(), email.lower().strip(), hashed.decode(), college_verified_name,
                 course, college_tier),
            ).lastrowid
            row = conn.execute("SELECT id,full_name,email,college,course,tier FROM students WHERE id=?",
                               (student_id,)).fetchone()
            return _start_session(conn, settings, row)
    except sqlite3.IntegrityError:
        return {"success": False, "message": "Unable to register with these details."}


def login_student(settings, email, password):
    failure = {"success": False, "message": "Invalid login details."}
    with connection(settings.db) as conn:
        row = conn.execute(
            "SELECT id,full_name,email,password,college,course,tier FROM students "
            "WHERE email=? AND is_active=1", (email.strip().lower(),),
        ).fetchone()
        try:
            if not row or not bcrypt.checkpw(password.encode(), row["password"].encode()):
                return failure
        except ValueError:
            return failure
        return _start_session(conn, settings, row)


def active_student(db, claims):
    with connection(db) as conn:
        row = conn.execute("""
            SELECT s.id, s.email, s.full_name AS name, s.course, s.college, s.tier,
                   a.id AS session_id,
                   EXISTS(SELECT 1 FROM terms_acceptance t WHERE t.student_id=s.id) AS accepted
              FROM students s JOIN sessions a ON a.student_id=s.id
             WHERE s.id=? AND a.id=? AND a.is_active=1 AND a.logout_at IS NULL AND s.is_active=1
        """, (int(claims["sub"]), claims["sid"])).fetchone()
        return dict(row) if row else None


def logout_student(db, student):
    with connection(db) as conn:
        count = conn.execute(
            "UPDATE sessions SET logout_at=CURRENT_TIMESTAMP,is_active=0 "
            "WHERE id=? AND student_id=? AND is_active=1",
            (student["session_id"], student["id"]),
        ).rowcount
        return {"success": count == 1}


def get_all_sessions(db):
    with connection(db) as conn:
        rows = conn.execute("""
            SELECT id, student_id, email, full_name, login_at, logout_at, is_active
            FROM sessions ORDER BY login_at DESC LIMIT 200
        """)
        return [dict(r) for r in rows]


def get_online_count(db):
    with connection(db) as conn:
        return conn.execute("""
            SELECT COUNT(*) FROM sessions a JOIN students s ON a.student_id=s.id
            WHERE a.is_active=1 AND s.is_active=1 AND a.logout_at IS NULL
              AND a.login_at > datetime('now','-24 hours')
        """).fetchone()[0]
