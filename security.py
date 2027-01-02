"""Private runtime settings and role-specific access tokens. No import-time I/O."""
from dataclasses import dataclass, field
from pathlib import Path
import hmac
import os
import re
import time

import jwt
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
ALGORITHM = "HS256"
LIFETIMES = {"student": 24 * 3600, "admin": 12 * 3600}


def strong_key(value):
    # Setup generates 32 random bytes as hex. Also accept equivalent URL-safe keys.
    return (bool(re.fullmatch(r"[a-fA-F0-9]{64,}|[A-Za-z0-9_-]{43,}", value))
            and len(set(value)) >= 12
            and not re.search(r"placeholder|example|change.?me|replace|your.?secret|"
                              r"password|insecure|default|0123456789|abcdefgh|qwerty", value, re.I)
            and not re.fullmatch(r"(.+)\1+", value))


@dataclass(frozen=True, repr=False)
class Settings:
    db: Path
    student_key: str
    admin_key: str
    admin_name: str
    admin_hash: str
    groq_key: str = ""
    sarvam_key: str = ""
    # The local web app uses a single worker. Restarting it ends all admin sessions.
    admins: dict = field(default_factory=dict, compare=False)

    @classmethod
    def load(cls, path=None, environ=None):
        env = os.environ if environ is None else environ
        config = dotenv_values(path or ROOT / ".env", interpolate=False, encoding="utf-8-sig")
        def value(name):
            return env.get(name, config.get(name)) or ""

        student, admin = value("JWT_SECRET"), value("ADMIN_JWT_SECRET")
        name, hashed = value("ADMIN_USERNAME"), value("ADMIN_PASSWORD_HASH")
        if (not strong_key(student) or not strong_key(admin) or student == admin
                or not name.strip() or name != name.strip()
                or not re.fullmatch(r"\$2[aby]\$(?:1[0-6])\$[./A-Za-z0-9]{53}", hashed)):
            raise RuntimeError("Missing or unsafe local authentication settings. Run setup_admin.py.")
        return cls(Path(value("MEDMENTOR_DB_PATH") or ROOT / "medmentor.db").resolve(),
                   student, admin, name, hashed, value("GROQ_API_KEY"), value("SARVAM_API_KEY"))


def csrf_proof(settings, role, session, nonce):
    """Bind a form to the current role and session, or to an anonymous browser."""
    if not session and not nonce:
        return None
    key = settings.student_key if role == "student" else settings.admin_key
    binding = "session:" + session if session else "anonymous:" + nonce
    message = f"medmentor-csrf-v1:{role}:{binding}".encode()
    return hmac.digest(key.encode(), message, "sha256").hex()


def issue_token(settings, role, subject, session_id):
    now = int(time.time())
    claims = {"sub": str(subject), "role": role, "sid": session_id,
              "iat": now, "exp": now + LIFETIMES[role], "iss": "medmentor-web-v7"}
    key = settings.student_key if role == "student" else settings.admin_key
    return jwt.encode(claims, key, algorithm=ALGORITHM)


def decode_token(settings, token, role):
    key = settings.student_key if role == "student" else settings.admin_key
    try:
        claims = jwt.decode(token, key, algorithms=[ALGORITHM], issuer="medmentor-web-v7",
                            options={"require": ["sub", "sid", "role", "iat", "exp", "iss"]})
        if (claims["role"] != role or not isinstance(claims["sub"], str)
                or type(claims["iat"]) is not int or type(claims["exp"]) is not int
                or not 0 < claims["exp"] - claims["iat"] <= LIFETIMES[role]):
            return None
        if role == "student":
            if (not re.fullmatch(r"[1-9]\d{0,18}", claims["sub"], re.ASCII)
                    or int(claims["sub"]) >= 2**63 or type(claims["sid"]) is not int
                    or not 0 < claims["sid"] < 2**63):
                return None
        elif (claims["sub"] != settings.admin_name or not isinstance(claims["sid"], str)
              or settings.admins.get(claims["sid"], 0) <= time.time()):
            return None
        return claims
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        return None
