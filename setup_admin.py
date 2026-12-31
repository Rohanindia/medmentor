"""Local, interactive security setup. Never pass passwords on the command line."""
import argparse
from getpass import GetPassWarning, getpass
from io import StringIO
import os
from pathlib import Path
import secrets
import tempfile
import warnings

import bcrypt
from dotenv.parser import parse_stream

from security import ROOT, Settings, strong_key


def new_key():
    while True:
        key = secrets.token_hex(32)
        if strong_key(key):
            return key


def configure(path, username, password, *, rotate=False):
    path = Path(path)
    if not username.strip() or any(c in username for c in "\r\n\0"):
        raise ValueError("Enter a single-line administrator name.")
    if len(password) < 12 or len(password.encode()) > 72:
        raise ValueError("Use at least 12 characters and at most 72 UTF-8 bytes.")
    source = path.read_bytes() if path.exists() else b""
    original = source.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in original else "\n"
    fields = {"ADMIN_USERNAME", "ADMIN_PASSWORD_HASH", "ADMIN_PASSWORD",
              "JWT_SECRET", "ADMIN_JWT_SECRET"}
    keep = []
    for item in parse_stream(StringIO(original)):
        if item.error:
            raise ValueError("Check local configuration syntax before setup.")
        if item.key not in fields:
            keep.append(item.original.string)
        elif item.key in ("JWT_SECRET", "ADMIN_JWT_SECRET") and not rotate:
            raise ValueError("Signing keys already exist. Explicitly request --rotate-keys.")
    body = "".join(keep)
    if body and not body.endswith("\n"):
        body += newline
    first, second = new_key(), new_key()
    while first == second:
        second = new_key()
    values = {
        "ADMIN_USERNAME": username.strip(),
        "ADMIN_PASSWORD_HASH": bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(),
        "JWT_SECRET": first, "ADMIN_JWT_SECRET": second,
    }
    for key, value in values.items():
        literal = value.replace("\\", "\\\\").replace("'", "\\'")
        body += f"{key}='{literal}'{newline}"
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".env.pending-", delete=False) as f:
            pending = Path(f.name)
            f.write(body.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        config = Settings.load(pending, environ={})
        if config.admin_name != username.strip() or config.admin_hash != values["ADMIN_PASSWORD_HASH"]:
            raise ValueError("Unable to validate local configuration.")
        if (path.read_bytes() if path.exists() else b"") != source:
            raise ValueError("Local configuration changed during setup. Try again.")
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotate-keys", action="store_true",
                        help="Replace both signing keys and invalidate existing tokens.")
    args = parser.parse_args()
    warnings.simplefilter("error", GetPassWarning)
    try:
        name = input("Administrator username: ")
        password = getpass("New administrator password (12+ characters): ")
        if password != getpass("Confirm password: "):
            raise SystemExit("Passwords did not match. Nothing saved.")
        configure(ROOT / ".env", name, password, rotate=args.rotate_keys)
    except (OSError, UnicodeError, RuntimeError, EOFError, GetPassWarning, ValueError):
        raise SystemExit("Setup stopped. Check the terminal, file permissions, configuration, "
                         "password length and --rotate-keys option.") from None
    print("Saved local settings. Restart the app and verify your administrator login.")


if __name__ == "__main__":
    main()
