"""Offline regression tests for the local web app and MCP."""
import asyncio
from contextlib import ExitStack, closing
from fnmatch import fnmatchcase
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import bcrypt
import httpx
import jwt
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent


def bearer(token):
    return {"Authorization": "Bearer " + token}


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        cls.db = db = tmp / "fake.db"
        original = sqlite3.connect

        def isolated(path, *args, **kwargs):
            if Path(path).resolve() != db:
                raise AssertionError("Database access outside test fixture")
            return original(path, *args, **kwargs)

        stack.enter_context(patch.dict(os.environ, {"MEDMENTOR_DB_PATH": str(db)}))
        connect = stack.enter_context(patch("sqlite3.connect", side_effect=isolated))
        cls.network = stack.enter_context(patch("httpx.AsyncClient.send", side_effect=AssertionError))
        stack.enter_context(patch("httpx.HTTPTransport.handle_request", side_effect=AssertionError))
        stack.enter_context(patch("requests.sessions.Session.request", side_effect=AssertionError))
        import setup_admin
        import security
        import bridge
        import server
        if connect.called or db.exists():
            raise AssertionError("SQLite access during import")
        cls.setup, cls.security, cls.app, cls.mcp = setup_admin, security, bridge.app, server
        cls.pw, cls.name = secrets.token_urlsafe(24), secrets.token_hex(6)
        cls.env = tmp / ".env"
        cls.env.write_text("MEDMENTOR_DB_PATH='" + db.as_posix() + "'\n"
                           "GROQ_API_KEY=synthetic\nSARVAM_API_KEY=synthetic\n", encoding="utf-8")
        setup_admin.configure(cls.env, cls.name, cls.pw)
        cls.cfg = security.Settings.load(cls.env, environ={})
        if cls.cfg.db != db:
            raise AssertionError("Wrong config path")

    def setUp(self):
        self.network.reset_mock()
        self.network.side_effect = AssertionError("Unexpected network")
        with patch.object(self.security.Settings, "load", return_value=self.cfg):
            self.client = self.enterContext(TestClient(self.app, headers={"X-MedMentor-Client": "api"}))
        self.student = self.register()
        self.h = bearer(self.student["token"])

    def register(self):
        r = self.client.post("/auth/register", json=dict(
            email=secrets.token_hex(6)+"@synthetic.edu", password=self.pw, full_name="Synthetic Student",
            college="Synthetic", course="MBBS"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["success"])
        return r.json()

    def admin(self):
        r = self.client.post("/admin/login", json={"username": self.name, "password": self.pw})
        self.assertTrue(r.json()["success"])
        return bearer(r.json()["token"])

    def test_setup_rotation(self):
        path = self.env.with_name("rotate.env")
        before = self.env.read_bytes() + b"# keep\r\nOTHER='dollar$literal'\r\nJWT_SECRET=placeholder\r\n"
        path.write_bytes(before)
        with self.assertRaises(ValueError):
            self.setup.configure(path, self.name, self.pw)
        with patch.object(self.setup.os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.setup.configure(path, self.name, self.pw, rotate=True)
        self.assertTrue(path.read_bytes() == before)
        self.assertFalse(list(path.parent.glob(".env.pending-*")))
        self.setup.configure(path, self.name, self.pw, rotate=True)
        data = path.read_bytes()
        for name in ("JWT_SECRET","ADMIN_JWT_SECRET","ADMIN_USERNAME","ADMIN_PASSWORD_HASH"):
            self.assertEqual(sum(l.startswith(name.encode()+b"=") for l in data.splitlines()), 1)
        self.assertTrue(b"# keep\r\nOTHER='dollar$literal'" in data)
        self.assertFalse(self.pw.encode() in data)
        new = self.security.Settings.load(path, environ={})
        self.assertTrue(new.groq_key == new.sarvam_key == "synthetic")
        self.assertTrue(new.admin_key != self.cfg.admin_key and new.student_key != self.cfg.student_key)
        self.assertTrue(bcrypt.checkpw(self.pw.encode(), new.admin_hash.encode()))
        old_admin = self.admin()
        new.admins.update(self.cfg.admins)
        with patch.object(self.app.state, "settings", new):
            self.assertEqual(self.client.get("/auth/verify", headers=self.h).status_code, 401)
            self.assertEqual(self.client.get("/admin/verify", headers=old_admin).status_code, 401)
            self.assertEqual(self.client.get("/admin/verify", headers=self.admin()).status_code, 200)

    def test_bad_config(self):
        for changes in ({"JWT_SECRET": ""}, {"ADMIN_JWT_SECRET": ""},
                        {"JWT_SECRET": self.cfg.admin_key}, {"JWT_SECRET": "short"},
                        {"ADMIN_JWT_SECRET": "placeholder_" + secrets.token_hex(32)},
                        {"JWT_SECRET": "x"*64}, {"ADMIN_PASSWORD_HASH": ""}, {"ADMIN_USERNAME": ""}):
            with self.assertRaises(RuntimeError):
                self.security.Settings.load(self.env, environ=changes)

    def test_startup_requires_configuration_before_sqlite(self):
        from bridge import lifespan
        async def check():
            with patch.object(self.security.Settings, "load", side_effect=RuntimeError), \
                 patch("bridge.init_db") as init:
                with self.assertRaises(RuntimeError):
                    async with lifespan(self.app):
                        self.fail("Unexpected startup")
                self.assertFalse(init.called)
        asyncio.run(check())

    def test_signed_wrong_session_and_expired_admin(self):
        other = self.register()
        claims = self.security.decode_token(self.cfg, self.student["token"], "student")
        claims["sid"] = other["session_id"]
        mismatch = jwt.encode(claims, self.cfg.student_key, algorithm="HS256")
        self.assertEqual(self.client.get("/auth/verify", headers=bearer(mismatch)).status_code,401)
        token = self.admin()["Authorization"].split()[1]
        claims = self.security.decode_token(self.cfg, token, "admin")
        claims.update(iat=int(time.time())-100, exp=int(time.time())-1)
        expired = jwt.encode(claims, self.cfg.admin_key, algorithm="HS256")
        self.assertEqual(self.client.get("/admin/stats", headers=bearer(expired)).status_code,401)

    def test_existing_hash_preserved(self):
        from auth import init_db
        email = self.student["student"]["email"]
        with closing(sqlite3.connect(self.db)) as conn:
            sql = "SELECT password FROM students WHERE email=?"
            before = conn.execute(sql, (email,)).fetchone()[0]
            init_db(self.db)
            self.assertTrue(conn.execute(sql, (email,)).fetchone()[0] == before)
            self.assertTrue(bcrypt.checkpw(self.pw.encode(), before.encode()))

    def test_same_origin_pages_and_college_form(self):
        for url in ("/app/", "/app/login.html", "/app/admin.html", "/app/session.js"):
            self.assertEqual(self.client.get(url).status_code, 200)
        result = self.client.post("/colleges/verify", json={"email":"test@synthetic.edu"})
        self.assertTrue(result.json()["valid"])
        self.assertEqual(self.client.get("/voice/languages").json()["supported"], ["english","hindi","kannada"])
        self.assertEqual(self.client.get("/health").json()["drug_interactions"], "unavailable")

    def test_setup_confirmation(self):
        before = self.env.read_bytes()
        with patch("sys.argv", ["setup_admin.py","--rotate-keys"]), \
             patch("builtins.input",return_value=self.name), \
             patch.object(self.setup,"ROOT",self.env.parent), \
             patch.object(self.setup,"getpass",side_effect=[self.pw,"mismatch"]):
            with self.assertRaises(SystemExit):
                self.setup.main()
        self.assertTrue(self.env.read_bytes()==before)

    def test_logins(self):
        body = {"email":self.student["student"]["email"], "password":self.pw}
        data = self.client.post("/auth/login", json=body).json()
        self.assertTrue(data["success"])
        self.assertEqual(self.client.get("/auth/verify", headers=bearer(data["token"])).status_code, 200)
        self.assertFalse(self.client.post("/auth/login", json={**body,"password":"invalid"}).json()["success"])
        self.assertFalse(self.client.post("/admin/login", json={"username":self.name,"password":"invalid"}).json()["success"])
        self.assertFalse(self.client.post("/admin/login", json={"username":"wrong","password":self.pw}).json()["success"])
        admin = self.admin()
        self.assertEqual(self.client.get("/admin/stats", headers=admin).status_code, 200)
        self.client.post("/admin/logout", headers=admin)
        self.assertEqual(self.client.get("/admin/stats", headers=admin).status_code, 401)

    def test_protected_routes(self):
        student_routes = [
            ("POST","/chat",{"message":"test"}), ("POST","/voice/chat",{"message":"test"}),
            ("POST","/voice/tts",{"text":"test"}), ("GET","/voice/tts/status",None),
            ("POST","/voice/detect-language",{"text":"test"}),
            ("POST","/tool",{"tool":"get_patient_case","arguments":{"patient_id":"fake"}}),
            ("POST","/terms/accept",{}),("GET","/auth/verify",None),("POST","/auth/logout",{})]
        admin_routes = [("GET","/admin/"+x,None) for x in
                        ("stats","verify","sessions","students","drug-checks")]
        admin_routes.extend([("PUT","/admin/students/1/toggle",None),
                             ("DELETE","/admin/students/1",None),("POST","/admin/logout",None)])
        for routes, wrong in [(student_routes,self.admin()),(admin_routes,self.h)]:
            for method,path,data in routes:
                for headers in ({},bearer("invalid"),wrong):
                    with self.subTest(method=method, path=path):
                        r = self.client.request(method,path,headers=headers,json=data)
                        self.assertEqual(r.status_code,401)
        self.assertFalse(self.network.called)

    def test_bad_claims(self):
        s = self.cfg
        base = self.security.decode_token(s,self.student["token"],"student")
        now = int(time.time())
        for changes in ({"iat":now-100,"exp":now-5},{"role":"admin"},{"sid":None},
                        {"sub":"absent"},{"iss":"old"},{"exp":now+999999}):
            t = jwt.encode({**base,**changes},s.student_key,algorithm="HS256")
            self.assertEqual(self.client.get("/auth/verify",headers=bearer(t)).status_code,401)
        t = jwt.encode(base,s.student_key,algorithm="HS384")
        self.assertEqual(self.client.get("/auth/verify",headers=bearer(t)).status_code,401)

    def test_ownership_terms_and_logout(self):
        other = self.register()
        h = self.h
        self.assertEqual(self.client.post("/auth/logout",headers=h,json={"session_id":other["session_id"]}).status_code,403)
        self.assertEqual(self.client.post("/terms/accept",headers=h,json={"email":other["student"]["email"]}).status_code,403)
        self.assertEqual(self.client.post("/terms/accept",headers=h,json={"accepted_at":"bogus"}).status_code,200)
        with closing(sqlite3.connect(self.db)) as conn:
            email, timestamp = conn.execute("SELECT email,accepted_at FROM terms_acceptance ORDER BY id DESC LIMIT 1").fetchone()
        self.assertTrue(email==self.student["student"]["email"] and timestamp!="bogus")
        self.assertTrue(self.client.post("/auth/logout",headers=h).json()["success"])
        self.assertEqual(self.client.get("/auth/verify",headers=h).status_code,401)
        self.assertEqual(self.client.post("/chat",headers=h,json={"message":"test"}).status_code,401)
        self.assertEqual(self.client.get("/auth/verify",headers=bearer(other["token"])).status_code,200)

    def test_deactivation_and_deletion(self):
        a = self.admin()
        for operation in ("toggle","delete"):
            h = bearer(self.register()["token"])
            identity = self.client.get("/auth/verify",headers=h).json()["student"]
            path = f"/admin/students/{identity['id']}"
            if operation == "toggle":
                self.assertTrue(self.client.put(path+"/toggle",headers=a).json()["success"])
            else:
                self.assertTrue(self.client.delete(path,headers=a).json()["success"])
            self.assertEqual(self.client.get("/auth/verify",headers=h).status_code,401)
            if operation == "toggle":
                self.client.put(path+"/toggle",headers=a)
                self.assertEqual(self.client.get("/auth/verify",headers=h).status_code,401)

    def test_origin_and_validation_errors(self):
        r = self.client.get("/auth/verify", headers={**self.h, "Origin":"https://foreign.invalid"})
        self.assertEqual(r.status_code,403)
        self.assertNotIn("access-control-allow-origin",r.headers)
        r = self.client.post("/auth/login",json={"password":self.pw})
        self.assertEqual(r.status_code,422)
        self.assertFalse(self.pw in r.text)

    def both(self,name,args):
        result = self.client.post("/tool",headers=self.h,json={"tool":name,"arguments":args}).json()
        mcp = asyncio.run(self.mcp.call_tool(name,args))
        self.assertTrue(mcp[0].text == result["result"])
        return result

    def test_drug_check_unavailable(self):
        r = self.both("get_drug_interactions", {"drug_one":"syntheticA","drug_two":"syntheticB"})
        self.assertFalse(r["available"])
        self.assertTrue("unavailable" in r["result"] and "synthetic" not in r["result"])
        self.assertFalse(self.network.called)

    def test_chat_cannot_start_interaction_check(self):
        for endpoint in ("/chat","/voice/chat"):
            for prompt in ("Check drug interactions", "दवा एक साथ", "ಒಟ್ಟಿಗೆ"):
                data = self.client.post(endpoint, headers=self.h, json={"message":prompt}).json()
                self.assertFalse(data["available"])
                self.assertTrue("unavailable" in data["response"])
        self.assertFalse(self.network.called)

    def test_mcp_definition_and_tool_dispatch(self):
        tools = asyncio.run(self.mcp.list_tools())
        self.assertEqual(len(tools), 4)
        self.assertTrue(self.both("get_clinical_question", {"difficulty":"advanced"})["available"])
        self.assertFalse(self.both("unsupported", {})["available"])

    def test_unknown_patient(self):
        calls = []
        def missing(request, **kw):
            calls.append(request.url.path)
            return httpx.Response(404,request=request)
        self.network.side_effect = missing
        r = self.both("get_patient_case", {"patient_id":"absent"})
        self.assertFalse(r["available"])
        self.assertEqual(calls,["/baseR4/Patient/absent"]*2)
        self.network.side_effect = lambda request, **kw: httpx.Response(
            200,request=request,json={"id":"different","resourceType":"Patient"})
        self.assertFalse(self.both("get_patient_case",{"patient_id":"absent"})["available"])
        self.assertFalse(self.both("get_patient_case",{})["available"])

    def test_empty_labs_and_outage(self):
        args = {"patient_id":"synthetic"}
        self.network.side_effect = lambda request, **kw: httpx.Response(
            200,request=request,json={"resourceType":"Bundle","entry":[]})
        result = self.both("get_lab_results",args)
        self.assertFalse(result["available"])
        self.assertFalse(any(c.isdigit() for c in result["result"]))
        self.network.side_effect = httpx.TimeoutException(self.pw)
        for tool in ["get_lab_results","get_patient_case"]:
            result = self.both(tool,args)
            self.assertFalse(result["available"])
            self.assertFalse(self.pw in result["result"])
            self.assertFalse(any(c.isdigit() for c in result["result"]))

    def test_valid_case_and_labs(self):
        def fake(request, **kw):
            if "/Patient/" in request.url.path:
                data = {"resourceType":"Patient","id":"synthetic"}
            else:
                observation = {"resourceType":"Observation","subject":{"reference":"Patient/synthetic"},
                               "valueQuantity":{"value":42,"unit":"test"},"code":{"text":"Test"}}
                entries = [{"resource":observation}] if "Observation" in request.url.path else []
                data = {"resourceType":"Bundle","entry":entries}
            return httpx.Response(200,request=request,json=data)
        self.network.side_effect = fake
        args = {"patient_id":"synthetic"}
        self.assertTrue(self.both("get_patient_case",args)["available"])
        self.assertTrue("42 test" in self.both("get_lab_results",args)["result"])

    def test_sanitized_provider_errors(self):
        self.network.side_effect = lambda request, **kw: httpx.Response(
            500,request=request,text=self.pw)
        with patch("bridge.get_medical_response_in_language",side_effect=RuntimeError(self.pw)):
            for endpoint,data in [("/chat",{"message":"test"}),("/voice/chat",{"message":"test"}),
                                  ("/voice/tts",{"text":"test"})]:
                r = self.client.post(endpoint,headers=self.h,json=data)
                self.assertFalse(self.pw in r.text)
                self.assertTrue(r.status_code == 503 or r.json().get("success") is False)

    def test_three_languages(self):
        self.network.side_effect = lambda request, **kw: httpx.Response(
            200,request=request,json={"choices":[{"message":{"content":"answer"}}]})
        with patch("voice.GoogleTranslator.translate",return_value="translated"), \
             patch.object(self.app.state.groq.chat.completions, "create") as create:
            create.return_value.choices = [Mock()]
            create.return_value.choices[0].message.content = "answer"
            for lang in ("english","hindi","kannada"):
                endpoint = "/chat" if lang == "english" else "/voice/chat"
                r = self.client.post(endpoint,headers=self.h,json={"message":"test","language":lang})
                self.assertEqual(r.status_code,200)
                self.assertTrue(r.json()["response"] in ("answer","translated"))


class PackagingTests(unittest.TestCase):
    def test_private_files(self):
        paths = [".env",".env.local",".env.production",".env.pending-test","medmentor.db",
                 "medmentor.db-wal","medmentor.db-shm","medmentor.db-journal","cache.sqlite3",
                 "backup.sqlite","cache.sqlite3-shm","logs/request.log","error.log","archive.bak",
                 "__pycache__/test.pyc","venv/test","backups/snapshot","frontend/.env",".git/config"]
        rules = (ROOT/".dockerignore").read_text().splitlines()
        for path in paths:
            if not path.startswith(".git/"):
                result = subprocess.run(["git","check-ignore","--no-index","-q","--",path],cwd=ROOT)
                self.assertEqual(result.returncode,0,path)
            self.assertTrue(self.excluded(path,rules),path)
        for line in (ROOT/"Dockerfile").read_text().splitlines():
            if line.startswith("COPY "):
                for source in line.split()[1:-1]:
                    self.assertTrue((ROOT/source).is_file())
                    self.assertFalse(self.excluded(source,rules),source)

    @staticmethod
    def excluded(path,rules):
        excluded = False
        for rule in rules:
            if rule and not rule.startswith("#") and fnmatchcase(path,rule.lstrip("!")):
                excluded = not rule.startswith("!")
        return excluded


if __name__ == "__main__":
    unittest.main()
