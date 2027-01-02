"""Cookie and CSRF regressions using the isolated SQLite and provider fixtures."""
import logging
import time
from unittest.mock import patch

import jwt

from test_security import bearer
from test_web import WebFixture


class BrowserSessions(WebFixture):
    client_headers = {}
    base_url = "https://medmentor.test"

    def setUp(self):
        super().setUp()
        self.credentials = {k: self.registration[k] for k in ("email", "password")}
        self.operator = {"username": self.settings.admin_name, "password": self.admin_password}

    def proof(self, role="auth"):
        response = self.client.get(f"/{role}/csrf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["csrf_token"]

    def write(self, path, data=None, method="POST", proof=None):
        if proof is None:
            proof = self.proof("admin" if path.startswith("/admin/") else "auth")
        return self.client.request(method, path, json=data, headers={
            "Origin": str(self.client.base_url).rstrip("/"), "X-CSRF-Token": proof,
        })

    def sign_in(self, role="auth", register=False):
        path = "/auth/register" if register else f"/{role}/login"
        data = self.registration if register else self.operator if role == "admin" else self.credentials
        before = self.proof(role)
        result = self.write(path, data, proof=before)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json()["success"])
        self.assertNotIn("token", result.json())
        self.assertNotIn("session_id", result.json())
        self.assertTrue(result.headers["X-CSRF-Token"] != before)
        self.assertTrue(result.headers["X-CSRF-Token"] == self.proof(role))
        return result

    def check_cookie(self, response, name, age, secure=True):
        cookie, = [v for v in response.headers.get_list("set-cookie") if v.startswith(name + "=")]
        attrs = {field.lower() for field in cookie.split("; ")[1:]}
        self.assertTrue({"httponly", "path=/", "samesite=lax", f"max-age={age}"} <= attrs)
        self.assertEqual("secure" in attrs, secure)
        self.assertTrue(any(attr.startswith("expires=") for attr in attrs))
        self.assertFalse(any(attr.startswith("domain=") for attr in attrs))

    def test_student_registration_login_refresh_and_logout(self):
        registration = self.sign_in(register=True)
        self.check_cookie(registration, "__Host-mm_student", 86400)
        self.assertNotIn("__Host-mm_student_csrf", self.client.cookies)
        self.assertEqual(self.write("/terms/accept").status_code, 200)
        for _ in range(2):
            self.assertEqual(self.client.get("/app/").status_code, 200)
            verified = self.client.get("/auth/verify")
            self.assertTrue(verified.headers["X-CSRF-Token"] == registration.headers["X-CSRF-Token"])
            student = verified.json()["student"]
            self.assertNotIn("session_id", student)
            self.assertTrue(student["accepted"])
            self.assertEqual(student["email"], self.credentials["email"])
        self.assertEqual(self.client.get("/admin/stats").status_code, 401)
        self.assertTrue(self.write("/auth/logout").json()["success"])
        self.assertEqual(self.client.get("/auth/verify").status_code, 401)
        self.check_cookie(self.sign_in(), "__Host-mm_student", 86400)
        session = self.client.cookies["__Host-mm_student"]
        logout = self.write("/auth/logout")
        self.assertTrue(logout.json()["success"])
        self.check_cookie(logout, "__Host-mm_student", 0)
        self.assertNotIn("__Host-mm_student", self.client.cookies)
        self.client.cookies.set("__Host-mm_student", session, domain="medmentor.test")
        self.assertEqual(self.client.get("/auth/verify").status_code, 401)
        self.assertNotIn("__Host-mm_student", self.client.cookies)

    def test_admin_login_refresh_logout_and_revocation(self):
        login = self.sign_in("admin")
        self.check_cookie(login, "__Host-mm_admin", 43200)
        session = self.client.cookies["__Host-mm_admin"]
        for _ in range(2):
            self.assertEqual(self.client.get("/app/admin.html").status_code, 200)
            verified = self.client.get("/admin/verify")
            self.assertTrue(verified.headers["X-CSRF-Token"] == login.headers["X-CSRF-Token"])
            self.assertTrue(verified.json()["valid"])
            self.assertEqual(self.client.get("/admin/stats").status_code, 200)
        self.assertEqual(self.client.get("/auth/verify").status_code, 401)
        logout = self.write("/admin/logout")
        self.assertTrue(logout.json()["success"])
        self.check_cookie(logout, "__Host-mm_admin", 0)
        self.assertNotIn("__Host-mm_admin", self.client.cookies)
        self.client.cookies.set("__Host-mm_admin", session, domain="medmentor.test")
        self.assertEqual(self.client.get("/admin/stats").status_code, 401)
        self.assertFalse(self.settings.admins)

    def test_http_loopback_only_and_forwarded_headers_do_not_change_cookie_policy(self):
        self.client.base_url = "http://127.0.0.1:8000"
        self.client.headers["X-Forwarded-Proto"] = "https"
        self.check_cookie(self.sign_in(register=True), "mm_student", 86400, secure=False)
        self.assertTrue(self.client.get("/auth/verify").json()["valid"])
        self.check_cookie(self.write("/auth/logout"), "mm_student", 0, secure=False)
        self.client.base_url = "http://untrusted.test"
        self.assertEqual(self.client.get("/auth/csrf").status_code, 403)
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_no_login_registration_or_logout_without_valid_csrf(self):
        for path, body in [("/auth/register", self.registration), ("/auth/login", self.credentials),
                           ("/admin/login", self.operator)]:
            for headers in [{}, {"Origin": self.base_url}, {"X-CSRF-Token": self.proof()},
                            {"Origin": self.base_url, "X-CSRF-Token": "invalid"}]:
                with self.subTest(path=path):
                    response = self.client.post(path, json=body, headers=headers)
                    self.assertEqual(response.status_code, 403)
                    self.assertNotIn("set-cookie", response.headers)
        old = self.proof()
        self.sign_in(register=True)
        self.sign_in("admin")
        self.assertEqual(self.write("/auth/logout", proof=old).status_code, 403)
        for method, path in [
            ("POST", "/auth/logout"), ("POST", "/admin/logout"), ("POST", "/terms/accept"),
            ("PUT", "/admin/students/1/toggle"), ("DELETE", "/admin/students/1"),
            ("POST", "/voice/chat"), ("POST", "/voice/tts"), ("POST", "/chat"), ("POST", "/tool"),
            ("POST", "/colleges/verify"), ("POST", "/voice/detect-language"),
        ]:
            with self.subTest(path=path):
                missing = self.client.request(method, path, headers={"Origin": self.base_url})
                self.assertEqual(missing.status_code, 403)
                self.assertEqual(self.write(path, method=method, proof="bad").status_code, 403)
        self.assertFalse(self.client.get("/auth/verify").json()["student"]["accepted"])
        self.assertEqual(self.client.get("/admin/verify").status_code, 200)
        self.send.assert_not_awaited()

    def test_proofs_are_bound_to_browser_role_and_session(self):
        anonymous = self.proof()
        self.client.cookies.clear()
        self.proof()
        self.assertEqual(self.write("/auth/register", self.registration, proof=anonymous).status_code, 403)
        self.sign_in(register=True)
        student = self.proof()
        self.sign_in("admin")
        admin = self.proof("admin")
        self.assertEqual(self.write("/admin/logout", proof=student).status_code, 403)
        self.assertEqual(self.write("/auth/logout", proof=admin).status_code, 403)
        self.assertTrue(self.write("/auth/logout", proof=student).json()["success"])
        self.assertEqual(self.client.get("/admin/stats").status_code, 200)
        self.sign_in()
        self.assertEqual(self.write("/terms/accept", proof=student).status_code, 403)
        self.assertTrue(self.write("/admin/logout", proof=admin).json()["success"])
        self.assertEqual(self.client.get("/auth/verify").status_code, 200)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/auth/verify", headers={"X-CSRF-Token": student}).status_code, 401)

    def test_swapped_role_cookies_and_expired_signed_sessions_are_rejected(self):
        self.sign_in(register=True)
        self.sign_in("admin")
        sessions = dict(self.client.cookies)
        self.client.cookies.clear()
        for role, route, key, other in [
            ("student", "/auth/verify", self.settings.student_key, "admin"),
            ("admin", "/admin/stats", self.settings.admin_key, "student"),
        ]:
            name = "__Host-mm_" + role
            claims = jwt.decode(sessions[name], key, algorithms=["HS256"])
            now = int(time.time())
            expired = jwt.encode({**claims, "iat": now-100, "exp": now-1}, key, algorithm="HS256")
            for invalid in [sessions["__Host-mm_" + other], expired, "malformed"]:
                self.client.cookies.set(name, invalid, domain="medmentor.test")
                self.assertEqual(self.client.get(route).status_code, 401)
                self.assertNotIn(name, self.client.cookies)

    def test_deactivation_and_reactivation_never_restore_old_session(self):
        self.sign_in(register=True)
        self.sign_in("admin")
        original = self.client.cookies["__Host-mm_student"]
        student = self.client.get("/auth/verify").json()["student"]
        path = f"/admin/students/{student['id']}/toggle"
        self.assertFalse(self.write(path, method="PUT").json()["is_active"])
        self.assertEqual(self.write("/terms/accept").status_code, 401)
        self.assertFalse(self.write("/auth/login", self.credentials).json()["success"])
        self.assertTrue(self.write(path, method="PUT").json()["is_active"])
        self.client.cookies.set("__Host-mm_student", original, domain="medmentor.test")
        self.assertEqual(self.client.get("/auth/verify").status_code, 401)
        self.sign_in()
        self.assertTrue(self.write(path.removesuffix("/toggle"), method="DELETE").json()["success"])
        self.assertEqual(self.client.get("/auth/verify").status_code, 401)

    def test_origin_and_fetch_metadata_rejection_even_with_correct_proof(self):
        self.sign_in(register=True)
        csrf = self.proof()
        for origin in ("https://foreign.test", "http://medmentor.test", "https://medmentor.test:8443",
                       "https://medmentor.test.foreign.test", "null", ""):
            headers = {"Origin": origin, "X-CSRF-Token": csrf}
            for method, path in [("OPTIONS", "/auth/login"), ("POST", "/auth/logout"),
                                 ("GET", "/auth/csrf"), ("GET", "/auth/verify")]:
                result = self.client.request(method, path, headers=headers)
                self.assertEqual(result.status_code, 403)
                self.assertNotIn("access-control-allow-origin", result.headers)
                self.assertNotIn("set-cookie", result.headers)
        for site in ("cross-site", "same-site"):
            result = self.client.get("/auth/csrf", headers={"Sec-Fetch-Site": site})
            self.assertEqual(result.status_code, 403)
        for duplicate in ("Origin", "X-CSRF-Token"):
            headers = [("Origin", self.base_url), ("X-CSRF-Token", csrf), (duplicate, "invalid")]
            self.assertEqual(self.client.post("/auth/logout", headers=headers).status_code, 403)
        self.assertTrue(self.client.get("/auth/verify").json()["valid"])

    def test_api_opt_in_cannot_expose_bearers_to_browser_or_bypass_csrf(self):
        api = {"X-MedMentor-Client": "api"}
        self.assertEqual(self.client.get("/auth/csrf", headers=api).status_code, 403)
        for marker in [{"Origin": self.base_url}, {"Sec-Fetch-Mode": "same-origin"},
                       {"Referer": self.base_url}, {"User-Agent": "Mozilla/5.0"},
                       {"Cookie": "unrelated=fixture"}, {"X-CSRF-Token": "invalid"}]:
            result = self.client.post("/auth/register", headers={**api, **marker}, json=self.registration)
            self.assertEqual(result.status_code, 403)
            self.assertNotIn("token", result.json())
        denied = self.client.post("/auth/register", headers=bearer("bad"), json=self.registration)
        self.assertEqual(denied.status_code, 403)
        response = self.client.post("/auth/register", headers=api, json=self.registration)
        self.assertNotIn("set-cookie", response.headers)
        headers = bearer(response.json()["token"])
        self.assertEqual(self.client.get("/auth/verify", headers=headers).status_code, 200)
        self.assertEqual(self.client.post("/terms/accept", headers=headers).status_code, 200)
        self.sign_in()
        for mixed in [api, headers, bearer("bad")]:
            self.assertEqual(self.client.post("/auth/logout", headers=mixed).status_code, 403)
            self.assertEqual(self.client.get("/auth/verify", headers=mixed).status_code, 403)
        self.assertTrue(self.client.get("/auth/verify").json()["valid"])

    def test_authentication_values_absent_from_responses_and_application_logs(self):
        with patch.object(logging.Logger, "handle") as logs:
            results = [self.sign_in(register=True), self.sign_in("admin")]
            tokens = list(self.client.cookies.values())
            results.extend([self.client.get("/auth/verify"), self.client.get("/admin/verify"),
                            self.write("/auth/login", {"password": self.credentials["password"]}),
                            self.write("/admin/login", {**self.operator, "password": "invalid"}),
                            self.write("/auth/logout"), self.write("/admin/logout")])
        self.assertEqual(results[4].status_code, 422)
        self.assertFalse(results[5].json()["success"])
        logged = "\n".join(call.args[0].getMessage() for call in logs.call_args_list)
        for result in results:
            self.assertEqual(result.headers["cache-control"], "no-store")
            visible = result.text + str({k: v for k, v in result.headers.items() if k != "set-cookie"})
            for value in [*tokens, self.credentials["password"], self.admin_password]:
                self.assertFalse(value in visible)
                self.assertFalse(value in logged)
