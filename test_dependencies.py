"""Dependency regressions for MedMentor's flat requirements.txt."""
from pathlib import Path
import ast
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parent
DISTRIBUTIONS = {"jwt": "pyjwt", "dotenv": "python-dotenv"}


def normalize(name):
    return re.sub(r"[-_.]+", "-", name.lower())


def direct_packages():
    packages = set()
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").splitlines():
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if match:
            packages.add(normalize(match.group(1)))
    return packages


class DependencyTests(unittest.TestCase):
    def test_imported_web_packages_declared(self):
        names = set()
        modules = "auth admin bridge server security voice clinical colleges setup_admin".split()
        files = [ROOT / (module + ".py") for module in modules] + list(ROOT.glob("test*.py"))
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(n.name.split(".")[0] for n in node.names)
                if isinstance(node, ast.ImportFrom) and not node.level and node.module:
                    names.add(node.module.split(".")[0])
        external = names - sys.stdlib_module_names - {path.stem for path in files}
        required = {normalize(DISTRIBUTIONS.get(name, name)) for name in external}
        missing = required - direct_packages()
        self.assertFalse(missing, "Missing direct dependencies: " + str(sorted(missing)))

    def test_auth_dependencies_import(self):
        import bcrypt
        import jwt
        self.assertTrue(callable(bcrypt.checkpw))
        self.assertTrue(callable(jwt.encode) and callable(jwt.decode))
        self.assertNotIn("jwt", direct_packages(), "Use PyJWT to provide the jwt module.")

    def test_api_dependencies_import(self):
        from fastapi import FastAPI
        from pydantic import BaseModel
        from httpx import AsyncClient
        for component in (FastAPI, BaseModel, AsyncClient):
            self.assertTrue(callable(component))
