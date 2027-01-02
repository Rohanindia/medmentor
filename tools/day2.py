"""MedMentor dependency lock and clean-room test runner for Python 3.12."""
from pathlib import Path
import argparse
import os
import subprocess
import shutil
import sys
import tempfile
import venv
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.lock"
MODULES = "admin auth bridge clinical colleges security server setup_admin voice".split()
FRONTEND = "admin.html index.html login.html logo.jpg session.js".split()
UV_VERSION = "0.13.15"


def run(*cmd, cwd, env):
    print(">", " ".join(map(str,cmd)), flush=True)
    subprocess.run([str(i) for i in cmd], check=True, cwd=cwd, env=env)


def temp_python(folder):
    venv.EnvBuilder(with_pip=True).create(folder)
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def stage(folder):
    # Deliberately exclude the local DB, backups, .env, bot and .git.
    folder.mkdir()
    if (ROOT / "frontend").is_symlink() or (ROOT / "frontend").is_junction():
        raise SystemExit("Expected a local frontend directory.")
    (folder / "frontend").mkdir()
    for filename in [*(m + ".py" for m in MODULES), "test_browser.js",
                     "requirements.txt", "Dockerfile", ".gitignore", ".dockerignore",
                     *("frontend/" + f for f in FRONTEND)]:
        source = ROOT / filename
        if source.is_symlink() or not source.is_file():
            raise SystemExit("Expected a regular project file: " + filename)
        shutil.copyfile(source, folder / filename)
    for extra in ROOT.glob("test*.py"):
        if extra.is_file() and not extra.is_symlink():
            shutil.copyfile(extra, folder / extra.name)


PYTHON_TESTS = """
import sys, unittest
from coverage import Coverage

# The staged source tree contains only application modules and test files.
cov = Coverage(branch=True, source=["."], omit=["test*.py"], data_file=None)
cov.set_option("run:relative_files", True)
with cov.collect():
    suite = unittest.defaultTestLoader.discover(".", pattern="test*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful() or result.testsRun < 78 or result.skipped:
    sys.exit("Expected at least 78 passing Python tests and no skips.")
if cov.report(show_missing=True, precision=2) < 95:
    sys.exit("Combined Python coverage is below 95%.")
cov.xml_report(outfile="coverage.xml")
cov.html_report(directory="htmlcov")
"""


def save_file(source, destination):
    out = tempfile.NamedTemporaryFile(dir=destination.parent, delete=False, suffix=".tmp")
    try:
        with out:
            out.write(source.read_bytes())
        os.replace(out.name, destination)
    finally:
        Path(out.name).unlink(missing_ok=True)


def save_coverage(project):
    xml = project / "coverage.xml"
    report = ElementTree.parse(xml).getroot()
    files = {item.attrib["filename"] for item in report.iter("class")}
    if files != {name + ".py" for name in MODULES} or any(
        source.text not in (None, "", ".") for source in report.iter("source")
    ):
        raise SystemExit("Expected repository-relative coverage for every application module.")
    for metric in ("lines", "branches"):
        covered = int(report.attrib[metric + "-covered"])
        total = int(report.attrib[metric + "-valid"])
        if not total:
            raise SystemExit("Missing coverage data for " + metric)
        print(f"Python {metric}: {covered}/{total} ({covered / total:.2%})")
    html = project / "htmlcov"
    output = ROOT / "htmlcov"
    if output.is_symlink() or output.is_junction() or not (html / "index.html").is_file():
        raise SystemExit("Expected a local HTML coverage directory and index.")
    output.mkdir(exist_ok=True)
    for page in html.iterdir():
        save_file(page, output / page.name)
    save_file(xml, ROOT / xml.name)
    print("Saved coverage.xml and htmlcov/index.html.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", action="store_true",
                        help="Resolve dependencies and save a lock only if all checks pass.")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Use the project's Python 3.12 interpreter.")
    if not shutil.which("node"):
        raise SystemExit("Node.js is required for test_browser.js.")
    if not shutil.which("git"):
        raise SystemExit("Git is required for the packaging tests.")
    if LOCK.is_symlink() or (LOCK.exists() and not LOCK.is_file()):
        raise SystemExit("Expected an ordinary requirements.lock file.")
    if not args.lock and not LOCK.is_file():
        raise SystemExit("No requirements.lock. Run with --lock once to generate it.")
    # Retain OS and tool settings, never pass real service keys to the test app.
    allowed = "PATH SYSTEMROOT WINDIR COMSPEC PATHEXT TEMP TMP TMPDIR HOME USERPROFILE LOCALAPPDATA APPDATA LANG LC_ALL SYSTEMDRIVE PROGRAMFILES".split()
    env = {k:v for k,v in os.environ.items() if k.upper() in allowed}
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1",
               PIP_CONFIG_FILE=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    with tempfile.TemporaryDirectory(prefix="medmentor-check-") as scratch:
        base = Path(scratch)
        project = base / "app"
        stage(project)
        # Day 1 runs git check-ignore against the copied rules. Never copy the real .git.
        run("git", "init", "--quiet", "--template=", cwd=project, env=env)
        candidate = project / LOCK.name
        if LOCK.exists():
            shutil.copyfile(LOCK, candidate)
        if args.lock:
            # Keep the resolver separate from the test environment.
            resolver = temp_python(base / "resolver")
            run(resolver, "-m", "pip", "install", "--only-binary=:all:",
                "uv==" + UV_VERSION, cwd=base, env=env)
            uv = resolver.with_name("uv.exe" if os.name == "nt" else "uv")
            run(uv, "--no-config", "pip", "compile", "requirements.txt", "--python-version", "3.12",
                "--universal", "--generate-hashes", "--no-header", "--no-annotate",
                "--output-file", candidate.name, "--quiet", cwd=project, env=env)
        py = temp_python(base / "clean")
        run(py, "-m", "pip", "install", "--require-hashes", "--only-binary=:all:",
            "-r", candidate.name, cwd=project, env=env)
        run(py, "-m", "pip", "check", cwd=project, env=env)
        # All top-level requirements must already be satisfied by the lock.
        run(py, "-m", "pip", "install", "--dry-run", "--no-index", "--no-deps",
            "-r", "requirements.txt", cwd=project, env=env)
        run(py, "-B", "-c", PYTHON_TESTS, cwd=project, env=env)
        run("node", "test_browser.js", cwd=project, env=env)
        save_coverage(project)
        if args.lock:
            save_file(candidate, LOCK)
            print("Saved requirements.lock.")
    print("Clean-environment checks completed. Review test counts and skips.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode or 1)
