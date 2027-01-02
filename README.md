# 🏥 MedMentor — AI Clinical Tutor

[![MedMentor tests](https://github.com/Rohanindia/medmentor/actions/workflows/medmentor-tests.yml/badge.svg?branch=main&event=push)](https://github.com/Rohanindia/medmentor/actions/workflows/medmentor-tests.yml)
[![Codecov](https://codecov.io/gh/Rohanindia/medmentor/branch/main/graph/badge.svg)](https://app.codecov.io/gh/Rohanindia/medmentor)

MedMentor is a local clinical reasoning tutor for medical students. This web
build is for education with fictional examples only. Use no identifiable patient
information. Drug interaction checks are disabled. An unavailable lookup provides
no clinical assessment.

## Run locally in Windows PowerShell

Use Python 3.12 and run these commands from the project root. For a new environment,
create the virtual environment and install the locked packages once.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements.lock
```

### Private setup

Run this manually in a private interactive terminal. Choose a new administrator
name and a unique, new password (at least 12 characters, at most 72 UTF-8 bytes).
Input is hidden for both password prompts.

```powershell
.\venv\Scripts\python.exe -B .\setup_admin.py --rotate-keys
```

This replaces both signing keys and the administrator settings in the ignored
local .env file while retaining unrelated settings. Restart after rotation.
Existing tokens stop working. Student passwords are unchanged. Environment
variables override the file, so remove stale overrides before testing. Never
share the file or put secrets in shell commands. Store it outside synchronized
folders or protect the local project directory from cloud synchronization.

### Start the web app

Startup can migrate an older SQLite database. For a test run, set
`MEDMENTOR_DB_PATH` to a fresh disposable database path before starting.

```powershell
.\venv\Scripts\python.exe -B .\bridge.py
```

Open http://127.0.0.1:8000/ for students or http://127.0.0.1:8000/app/admin.html
for the administrator. Verify a fresh login and logout. Use one local server
process. Administrator sessions expire after 12 hours or on restart. Student
sessions use SQLite and expire after 24 hours. The default database is
`medmentor.db` in the project root.

### Browser and API sessions

Students and administrators have separate host-only, HttpOnly, SameSite=Lax
cookies. HTTPS adds Secure and the `__Host-` prefix. Plain HTTP browser sessions
are limited to localhost, 127.0.0.1 and [::1]. Use one hostname consistently.
When terminating HTTPS at a proxy, preserve the public host and configure the
server to trust scheme information only from that proxy. Keep request bodies,
Authorization, Cookie and Set-Cookie out of proxy and application logs.

Browser writes, including login, registration and logout, require a matching
Origin and an X-CSRF-Token header. The pages get an initial proof from
`/auth/csrf` or `/admin/csrf`. Login and verification return the session's
proof in a response header. Scripts keep this proof in memory. It cannot
authenticate a request on its own. Old credentials are removed from browser
storage on page load. Logging out clears other tabs for the same role using
BroadcastChannel or a temporary storage event. The message contains only a
logout signal. Tabs hide private content while checking the session on
return, including after Back or Forward navigation. Active tabs also check
once a minute for expiry. If logout cannot be confirmed, reconnect and retry.

Non-browser clients that need a JSON bearer token must send
`X-MedMentor-Client: api` on `POST /auth/register`, `POST /auth/login` or
`POST /admin/login`. Non-browser clients must also send
`X-MedMentor-Client: api` when calling `POST /colleges/verify` without a bearer
token. Use `Authorization: Bearer <token>` on protected requests, including
logout. Keep this flow separate from cookies, browser headers and CSRF proofs.
There is no cross-origin browser access.

Do not expose this local development setup publicly. College email screening
checks the mailbox syntax and academic domain. It does not verify mailbox
ownership. Account deactivation revokes the student's current sessions.

Terms acceptance is tied to the signed-in student's permanent account ID.
On the next startup, an older database gains a nullable student ID column and
an index in one transaction. Existing email-only entries remain intact for
history. Students with only those entries must accept again, because the same
address may have belonged to a deleted account.

### Verify a clean install and run all tests

Use Python 3.12, Git and Node.js 24. Run this from the repository root.
No administrator setup or provider keys are required.

```powershell
.\venv\Scripts\python.exe -B .\tools\day2.py
```

The runner downloads public wheels as needed, checks their hashes in a fresh
environment, runs `pip check` and verifies that all direct requirements are
satisfied. It leaves the existing venv alone. The tests use a temporary project,
synthetic accounts, temporary SQLite databases and mocked services. Expect 78
Python tests covering browser sessions, security, packaging, dependencies,
language handling, clinical tools, MCP and web routes. Node.js runs 12 separate
checks with simulated tabs, DOM events and HTTP responses, including logout,
expiry, page restoration and late responses. It does not launch a browser.

### Read the coverage reports

Both verification commands measure Python lines and branches with coverage.py.
After the Python and Node.js checks pass, open `htmlcov/index.html` to inspect
missed statements and branches by module. The runner requires at least 95%
combined statement and branch coverage. `coverage.xml` contains separate line
and branch counts with repository-relative filenames. Both reports are ignored
by Git.

Coverage includes the nine Python application modules staged by `tools/day2.py`.
Tests, tooling, the WhatsApp bot and frontend JavaScript are outside this metric.
The Node.js regression runs separately.

Pull requests and manual runs use read-only permissions. After a successful push
to `main` in `Rohanindia/medmentor`, a separate job downloads that run's XML
artifact and authenticates to Codecov through GitHub OIDC. Only that job can
request an identity token. An upload error fails the workflow. No permanent
upload secret is needed. The badges reflect published results on `main`.

### Update dependencies

Keep direct packages in `requirements.txt`. After changing them, run these commands
one at a time. The first uses a separate installation of uv 0.13.15 and replaces
`requirements.lock` only after all checks pass. The second verifies that lock in
another clean environment.

```powershell
.\venv\Scripts\python.exe -B .\tools\day2.py --lock
.\venv\Scripts\python.exe -B .\tools\day2.py
```

Review the lock diff alongside any changes to the direct dependencies. Include
the lock with the GitHub Actions workflow, which runs the locked check on
Ubuntu for pull requests to main, pushes to main and manual runs.

### Run the security suite offline

```powershell
.\venv\Scripts\python.exe -B -m unittest -v test_security test_sessions
```

The tests use temporary configuration, synthetic accounts and simulated services.
They require Git and the Python dependencies. No real service keys are needed.

## Clinical tools

FastAPI serves the browser and uses clinical.py directly. The optional standard
input/output MCP server in server.py shares the same functions. It runs separately
and has no browser connection indicator.

| Tool | Behavior |
|---|---|
| get_patient_case | Looks up exactly the selected public HAPI FHIR R4 sandbox ID |
| get_lab_results | Requests up to 10 measurements by default. Set `max_results` to an integer from 1 to 50 to change the limit. |
| get_drug_interactions | Always unavailable, with no warnings or clearance |
| get_clinical_question | Provides a general practice prompt by difficulty |

Missing results and service outages do not load demonstration records.
The health endpoint reports the local process status only.

## Language and privacy

Select English, Hindi or Kannada. Browser speech recognition depends on browser
support and microphone permission. English chat uses Groq. Hindi and Kannada
may also use Google translation. Speech output may use Sarvam, Google audio or
the browser. Questions, case context and speech can leave the computer. The
configured Groq and Sarvam models may be unavailable on current accounts.
Check compatibility before relying on either service. GROQ_API_KEY and
SARVAM_API_KEY are optional local provider settings. Never commit their values.

### 🎨 4. Claude-Style Premium Chat UI
Upgraded typography and reading layout inspired by Anthropic's Claude:
- **Lora Serif Font** for AI responses — offering an elegant, textbook-like reading experience.
- **Inter Sans Font** for user text — clean, modern, and highly readable.
- **Custom Markdown Parser:** Displays **bold**, *italic*, `# headings`, `inline code`, blockquotes with left borders, bullet lists with custom accent dots, and horizontal dividers.
- **Micro-Animations:** Sleek transitions, pulsing record indicator, and bouncing thinking dots.

---
## 📄 License

MIT License — Free to use, modify, and share.
