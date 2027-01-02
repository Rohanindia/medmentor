"""API regressions with real authentication and a fresh synthetic database per test."""
import base64
import io
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import bcrypt
import httpx
from fastapi.testclient import TestClient

from test_security import bearer


def synthetic_wav(frames=b"\x00\x00" * 32):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        stream.writeframes(frames)
    return base64.b64encode(audio.getvalue()).decode("ascii")


class WebFixture(unittest.TestCase):
    providers = False
    client_headers = {"X-MedMentor-Client": "api"}
    base_url = "http://testserver"

    @classmethod
    def setUpClass(cls):
        cls.admin_password = secrets.token_urlsafe(24)
        cls.admin_hash = bcrypt.hashpw(cls.admin_password.encode(), bcrypt.gensalt()).decode()

    def setUp(self):
        db = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "synthetic.db"
        connect = sqlite3.connect

        def isolated(path, *args, **kwargs):
            if Path(path).resolve() != db:
                raise AssertionError("Database access outside test fixture")
            return connect(path, *args, **kwargs)

        self.enterContext(patch("sqlite3.connect", side_effect=isolated))
        self.send = self.enterContext(patch("httpx.AsyncClient.send", side_effect=AssertionError))
        self.enterContext(patch("httpx.HTTPTransport.handle_request", side_effect=AssertionError))
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        import bridge
        from security import Settings

        key = "synthetic" if self.providers else ""
        self.settings = Settings(
            db=db, student_key=secrets.token_hex(32), admin_key=secrets.token_hex(32),
            admin_name="fixture-admin", admin_hash=self.admin_hash, groq_key=key, sarvam_key=key,
        )
        self.enterContext(patch.object(Settings, "load", return_value=self.settings))
        self.groq = self.enterContext(patch.object(bridge, "Groq"))
        self.client = self.enterContext(TestClient(bridge.app, base_url=self.base_url,
                                                   headers=self.client_headers))
        self.registration = {
            "email": "student@synthetic.edu", "full_name": "Synthetic Student",
            "college": "Unverified user input", "course": "MBBS", "password": secrets.token_urlsafe(20),
        }

    def register(self, **fields):
        response = self.client.post("/auth/register", json={**self.registration, **fields})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        return bearer(data["token"])

    def student(self, headers):
        response = self.client.get("/auth/verify", headers=headers)
        self.assertEqual(response.status_code, 200)
        return response.json()["student"]

    def login(self, **fields):
        credentials = {key: self.registration[key] for key in ("email", "password")}
        response = self.client.post("/auth/login", json={**credentials, **fields})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def admin(self):
        response = self.client.post("/admin/login", json={
            "username": self.settings.admin_name, "password": self.admin_password,
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        return bearer(response.json()["token"])


class TermsMigrationTests(unittest.TestCase):
    def test_legacy_acceptance_retained_but_never_inferred_from_email(self):
        from auth import active_student, connection, init_db

        db = Path(self.enterContext(tempfile.TemporaryDirectory())) / "legacy.db"
        with connection(db) as conn:
            conn.executescript("""
                CREATE TABLE students (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT, email TEXT UNIQUE,
                    password TEXT, college TEXT, course TEXT, is_active INTEGER DEFAULT 1
                );
                INSERT INTO students(id, full_name, email) VALUES (7, 'Synthetic', 'fixture@demo.edu');
                CREATE TABLE terms_acceptance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL,
                    accepted_at TEXT NOT NULL, ip_address TEXT
                );
                INSERT INTO terms_acceptance VALUES (3, 'fixture@demo.edu', '2025-01-01', '192.0.2.1');
                INSERT INTO terms_acceptance VALUES (4, 'deleted@demo.edu', '2025-03-01', NULL);
            """)
            original = [tuple(r) for r in conn.execute("SELECT * FROM terms_acceptance ORDER BY id")]

        init_db(db)
        with connection(db) as conn:
            conn.execute("INSERT INTO sessions(student_id,email,full_name) VALUES (7,'fixture@demo.edu','Synthetic')")
        init_db(db)
        student = active_student(db, {"sub": "7", "sid": 1})
        self.assertFalse(student["accepted"])
        with connection(db) as conn:
            migrated = conn.execute(
                "SELECT id,email,accepted_at,ip_address,student_id FROM terms_acceptance ORDER BY id"
            )
            self.assertEqual([tuple(r) for r in migrated], [row + (None,) for row in original])


class AccountTests(WebFixture):
    def test_reused_email_requires_new_acceptance_bound_to_current_student(self):
        from auth import connection, init_db

        old = self.register()
        old_id = self.student(old)["id"]
        self.assertFalse(self.student(old)["accepted"])
        self.assertEqual(self.client.post("/terms/accept", headers=old).status_code, 200)
        self.assertTrue(self.student(old)["accepted"])
        deleted = self.client.delete(f"/admin/students/{old_id}", headers=self.admin())
        self.assertTrue(deleted.json()["success"])
        replacement = self.register()
        new_id = self.student(replacement)["id"]
        self.assertNotEqual(old_id, new_id)
        self.assertFalse(self.student(replacement)["accepted"])
        accepted = self.client.post("/terms/accept", headers=replacement, json={"student_id": old_id})
        self.assertEqual(accepted.status_code, 200)
        init_db(self.settings.db)
        self.assertTrue(self.student(replacement)["accepted"])
        with connection(self.settings.db) as conn:
            records = conn.execute("SELECT student_id FROM terms_acceptance ORDER BY id")
            self.assertEqual([row["student_id"] for row in records], [old_id, new_id])

    def test_invalid_registration_never_creates_account_or_session(self):
        for fields in [
            {"college": ""}, {"full_name": " X "}, {"password": "short"},
            {"password": "ಕ" * 25},  # 75 UTF-8 bytes.
            {"email": "student@gmail.com"}, {"email": "student@unlisted.invalid"},
            {"course": "unlisted"},
        ]:
            with self.subTest(field=next(iter(fields))):
                response = self.client.post("/auth/register", json={**self.registration, **fields})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()["success"])
                self.assertNotIn("token", response.json())
        admin = self.admin()
        self.assertEqual(self.client.get("/admin/students", headers=admin).json()["students"], [])
        self.assertEqual(self.client.get("/admin/sessions", headers=admin).json()["sessions"], [])

    def test_duplicate_email_preserves_original_login_and_session(self):
        original = self.register()
        other_password = secrets.token_urlsafe(20)
        duplicate = {**self.registration, "email": " STUDENT@SYNTHETIC.EDU ", "password": other_password}
        response = self.client.post("/auth/register", json=duplicate)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["success"])
        self.assertNotIn("token", response.json())
        self.assertFalse(self.login(password=other_password)["success"])
        self.assertEqual(self.student(original)["email"], self.registration["email"])
        admin = self.admin()
        self.assertEqual(self.client.get("/admin/students", headers=admin).json()["count"], 1)
        self.assertEqual(self.client.get("/admin/sessions", headers=admin).json()["online_count"], 1)
        self.assertTrue(self.login()["success"])

    def test_oversized_login_password_rejected_for_both_roles(self):
        self.register()
        oversized = "x" * 73
        student = self.login(password=oversized)
        admin = self.client.post("/admin/login", json={
            "username": self.settings.admin_name, "password": oversized,
        }).json()
        for result in (student, admin):
            self.assertFalse(result["success"])
            self.assertNotIn("token", result)

    def test_logout_only_closes_calling_session_and_reports_timestamp(self):
        first = self.register()
        second = bearer(self.login()["token"])
        sid = self.student(first)["session_id"]
        other_sid = self.student(second)["session_id"]
        self.assertNotEqual(sid, other_sid)
        admin = self.admin()
        self.assertEqual(self.client.get("/admin/sessions", headers=admin).json()["online_count"], 2)
        refused = self.client.post("/auth/logout", headers=first, json={"session_id": other_sid})
        self.assertEqual(refused.status_code, 403)
        self.assertTrue(self.client.post("/auth/logout", headers=first, json={"session_id": sid}).json()["success"])
        self.assertEqual(self.client.get("/auth/verify", headers=first).status_code, 401)
        self.assertEqual(self.student(second)["session_id"], other_sid)
        report = self.client.get("/admin/sessions", headers=admin).json()
        self.assertEqual(report["online_count"], 1)
        sessions = {row["id"]: row for row in report["sessions"]}
        self.assertEqual(set(sessions), {sid, other_sid})
        self.assertFalse(sessions[sid]["is_active"])
        self.assertTrue(sessions[sid]["logout_at"])
        self.assertTrue(sessions[other_sid]["is_active"])
        self.assertIsNone(sessions[other_sid]["logout_at"])

    def test_deactivation_revokes_all_sessions_without_affecting_peer(self):
        first = self.register()
        second = bearer(self.login()["token"])
        peer = self.register(email="peer@synthetic.edu")
        account = self.student(first)["id"]
        admin = self.admin()
        url = f"/admin/students/{account}/toggle"
        self.assertFalse(self.client.put(url, headers=admin).json()["is_active"])
        self.assertFalse(self.login()["success"])
        report = self.client.get("/admin/sessions", headers=admin).json()
        self.assertEqual(report["online_count"], 1)
        closed = [s for s in report["sessions"] if s["student_id"] == account]
        self.assertEqual(len(closed), 2)
        self.assertTrue(all(not s["is_active"] and s["logout_at"] for s in closed))
        stats = self.client.get("/admin/stats", headers=admin).json()
        self.assertEqual((stats["total_students"], stats["active_students"], stats["inactive_students"]),
                         (2, 1, 1))
        self.assertEqual(self.student(peer)["email"], "peer@synthetic.edu")
        self.assertTrue(self.client.put(url, headers=admin).json()["is_active"])
        for old in (first, second):
            self.assertEqual(self.client.get("/auth/verify", headers=old).status_code, 401)
        self.assertTrue(self.login()["success"])

    def test_admin_directory_uses_verified_college_and_excludes_secrets(self):
        headers = self.register(email=" Test@AIIMS.EDU ")
        admin = self.admin()
        directory = self.client.get("/admin/students", headers=admin).json()
        self.assertEqual(directory["count"], 1)
        row, = directory["students"]
        self.assertEqual(row["id"], self.student(headers)["id"])
        self.assertEqual((row["email"], row["college"], row["tier"]),
                         ("test@aiims.edu", "AIIMS New Delhi", 1))
        self.assertEqual(set(row), {"id", "full_name", "email", "college", "course",
                                    "tier", "created_at", "is_active"})
        checks = self.client.get("/admin/drug-checks", headers=admin).json()
        self.assertEqual(checks, {"success": True, "checks": [], "count": 0})

    def test_missing_student_operations_leave_existing_account_intact(self):
        student = self.register()
        admin = self.admin()
        missing = self.student(student)["id"] + 1
        for method, suffix in [("PUT", "/toggle"), ("DELETE", "")]:
            response = self.client.request(method, f"/admin/students/{missing}{suffix}", headers=admin)
            self.assertEqual(response.json(), {"success": False, "message": "Student not found"})
        self.assertEqual(self.student(student)["email"], self.registration["email"])

    def test_expired_admin_session_is_pruned_on_login(self):
        self.settings.admins["expired"] = 0
        first = self.admin()
        second = self.admin()
        self.assertNotIn("expired", self.settings.admins)
        self.assertEqual(len(self.settings.admins), 2)
        self.client.post("/admin/logout", headers=first)
        self.assertEqual(self.client.get("/admin/verify", headers=first).status_code, 401)
        self.assertEqual(self.client.get("/admin/verify", headers=second).status_code, 200)

    def test_unconfigured_chat_and_speech_do_not_contact_providers(self):
        user = self.register()
        for endpoint in ("/chat", "/voice/chat"):
            response = self.client.post(endpoint, headers=user, json={"message": "Example"})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"], "Tutor service unavailable.")
        status = self.client.get("/voice/tts/status", headers=user).json()
        self.assertFalse(status["sarvam_configured"])
        speech = self.client.post("/voice/tts", headers=user, json={"text": "Example"}).json()
        self.assertFalse(speech["success"])
        self.assertNotIn("audio", speech)
        self.groq.assert_not_called()
        self.send.assert_not_awaited()


class CollegeTests(WebFixture):
    def verify(self, email):
        response = self.client.post("/colleges/verify", json={"email": email})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_directory_matches_verification_and_tier_counts(self):
        directory = self.client.get("/colleges/list").json()
        stats = self.client.get("/colleges/stats").json()
        rows = directory["colleges"]
        self.assertEqual(len(rows), directory["total"])
        self.assertEqual(len(rows), stats["total_verified"])
        self.assertEqual(rows, sorted(rows, key=lambda row: (row["tier"], row["name"])))
        for domain, tier in [("nimhans.ac.in", 1), ("bmcri.org", 2), ("amrita.edu", 3)]:
            with self.subTest(domain=domain):
                result = self.verify(f" Synthetic@{domain.upper()} ")
                self.assertTrue(result["valid"])
                self.assertEqual(result["tier"], tier)
                group = [row for row in rows if row["tier"] == tier]
                self.assertEqual(len(group), stats[f"tier_{tier}_count"])
                self.assertIn((domain, result["college"]), [(r["domain"], r["name"]) for r in group])

    def test_unlisted_academic_domains_use_tier_three(self):
        for domain in ("synthetic.ac.in", "synthetic.edu.in", "synthetic.edu"):
            with self.subTest(domain=domain):
                result = self.verify("fixture@" + domain)
                self.assertTrue(result["valid"])
                self.assertEqual(result["tier"], 3)
                self.assertIn(domain, result["college"])

    def test_malformed_addresses_cannot_verify_or_register(self):
        invalid = [
            "@synthetic.edu", "two@@synthetic.edu", "a@b@synthetic.edu",
            ".test@synthetic.edu", "test.@synthetic.edu", "a..b@synthetic.edu",
            "a b@synthetic.edu", "a\nb@synthetic.edu", "a@.edu", "a@bad..edu",
            "a@-bad.edu", "a@bad-.edu", "a@bad_domain.ac.in", "a@bad domain.edu.in",
            "a" * 65 + "@synthetic.edu", "a@" + "b" * 64 + ".edu",
            "a@" + ("b" * 62 + ".") * 4 + "edu",
        ]
        self.assertEqual([e for e in invalid if self.verify(e)["valid"]], [])
        for email in invalid[:3]:
            result = self.client.post("/auth/register", json={**self.registration, "email": email})
            self.assertFalse(result.json()["success"])
            self.assertNotIn("token", result.json())

    def test_supported_college_addresses_preserve_tags_and_subdomains(self):
        for address, tier in [("  First.Last+lab@NIMHANS.AC.IN  ", 1),
                              ("o'neil_2@lab-1.school.edu.in", 3), ("test-1@bmcri.org", 2)]:
            with self.subTest(email=address):
                result = self.verify(address)
                self.assertTrue(result["valid"])
                self.assertEqual(result["tier"], tier)

    def test_blocked_and_unrecognized_domains_receive_no_tier(self):
        for email in ["test@GMAIL.COM", "test@outlook.com", "test@aiims.edu.invalid",
                      "test@unknown.invalid", "missing-at.edu", "test@", ""]:
            with self.subTest(email=email):
                result = self.verify(email)
                self.assertFalse(result["valid"])
                self.assertIsNone(result["college"])
                self.assertIsNone(result["tier"])
                if email.lower().endswith(("gmail.com", "outlook.com")):
                    self.assertIn("Personal emails", result["reason"])


class ProviderRouteTests(WebFixture):
    providers = True

    def test_voice_chat_rejects_peer_id_before_calling_tutor(self):
        user = self.register()
        peer = self.register(email="peer@synthetic.edu")
        create = self.groq.return_value.chat.completions.create
        data = {"message": "Example", "student_id": str(self.student(peer)["id"])}
        self.assertEqual(self.client.post("/voice/chat", headers=user, json=data).status_code, 403)
        create.assert_not_called()
        create.return_value.choices = [Mock()]
        create.return_value.choices[0].message.content = "Synthetic response"
        data["student_id"] = str(self.student(user)["id"])
        response = self.client.post("/voice/chat", headers=user, json=data)
        self.assertEqual(response.json()["response"], "Synthetic response")
        create.assert_called_once()

    def test_voice_input_validation_and_language_metadata(self):
        user = self.register()
        url = "/voice/detect-language"
        for text, expected in [("ಕನ್ನಡ", "kn-IN"), ("हिन्दी", "hi-IN"), ("", "en-US")]:
            result = self.client.post(url, headers=user, json={"text": text}).json()
            self.assertEqual(result["language"]["speech_lang"], expected)
            self.assertEqual(result["detected"], result["language"]["code"])
        for data in ({}, {"text": None}, {"text": ["invalid"]}):
            response = self.client.post(url, headers=user, json=data)
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json(), {"detail": "Invalid request."})
        self.send.assert_not_awaited()

    def test_speech_validates_text_and_bounds_provider_request(self):
        user = self.register()
        url = "/voice/tts"
        empty = self.client.post(url, headers=user, json={"text": " \t"}).json()
        self.assertFalse(empty["success"])
        self.send.assert_not_awaited()
        self.send.side_effect = None
        audio = synthetic_wav()
        self.send.return_value = httpx.Response(200, json={"audios": [audio]})
        response = self.client.post(url, headers=user, json={"text": "ಕ" * 501, "language": "kannada"})
        self.assertTrue(response.json()["success"])
        self.assertEqual(response.json()["audio"], audio)
        self.assertEqual(response.json()["format"], "wav")
        request = json.loads(self.send.await_args.args[0].content)
        self.assertEqual(request["inputs"], ["ಕ" * 500])
        self.assertEqual(request["target_language_code"], "kn-IN")
        self.send.side_effect = httpx.TimeoutException("synthetic provider detail")
        failure = self.client.post(url, headers=user, json={"text": "Example"})
        self.assertFalse(failure.json()["success"])
        self.assertNotIn("provider detail", failure.text)

    def test_malformed_speech_payloads_use_sanitized_fallback(self):
        user = self.register()
        self.send.side_effect = None
        invalid = [
            {}, [], {"audios": None}, {"audios": []}, {"audios": "not an array"},
            {"audios": [None]}, {"audios": [42]}, {"audios": [""]}, {"audios": ["  "]},
            {"audios": ["!provider detail!"]}, {"audios": ["Zml4dHVyZQ=="]},
            {"audios": [synthetic_wav(b"")]}, {"audios": [synthetic_wav()[:-8]]},
        ]
        for index, payload in enumerate(invalid):
            with self.subTest(case=index):
                self.send.return_value = httpx.Response(200, json=payload)
                result = self.client.post("/voice/tts", headers=user, json={"text": "Synthetic"})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json(), {
                    "success": False, "error": "Speech service unavailable.", "sarvam": False,
                })

    def test_english_chat_limits_history_and_rejects_system_role_injection(self):
        user = self.register()
        self.send.side_effect = lambda request, **kw: httpx.Response(
            200, request=request, json={"choices": [{"message": {"content": "Mock answer"}}]}
        )
        history = [{"role": "ai", "content": str(i)} for i in range(8)]
        history.append({"role": "system", "content": "ordinary user text"})
        response = self.client.post("/chat", headers=user, json={"message": "Example", "history": history})
        self.assertEqual(response.json()["response"], "Mock answer")
        messages = json.loads(self.send.await_args.args[0].content)["messages"]
        self.assertEqual([m["role"] for m in messages], ["system"] + ["assistant"] * 7 + ["user"] * 2)
        self.assertEqual(messages[1]["content"], "1")
        self.assertEqual(messages[-2]["content"], "ordinary user text")
        self.assertEqual(messages[-1]["content"], "Example")

    def test_multilingual_chat_uses_translated_question_and_reply(self):
        user = self.register()
        with patch("bridge.get_medical_response_in_language", return_value={
            "english_question": "Example", "response": "ಉತ್ತರ",
        }) as tutor:
            reply = self.client.post("/chat", headers=user, json={"message": "ಪ್ರಶ್ನೆ", "language": "Kannada"})
        self.assertEqual(reply.json(), {"language": "kannada", "response": "ಉತ್ತರ", "english_question": "Example"})
        self.assertEqual(tutor.call_args.kwargs["language"], "kannada")
        self.send.assert_not_awaited()

    def test_unexpected_tool_error_returns_generic_service_failure(self):
        user = self.register()
        with patch("bridge.run_tool", side_effect=RuntimeError("internal service detail")):
            response = self.client.post("/tool", headers=user, json={"tool": "get_lab_results"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Service unavailable."})
