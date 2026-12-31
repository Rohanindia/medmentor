# 🏥 MedMentor — AI Clinical Tutor

MedMentor is a local clinical reasoning tutor for medical students. This Day 1 web
build is for education with fictional examples only. Use no identifiable patient
information. Drug interaction checks are disabled. An unavailable lookup provides
no clinical assessment.

## Run locally in Windows PowerShell

Use Python 3.12 and run these commands from the project root. For a new environment,
create the virtual environment and install the requirements once.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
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

```powershell
.\venv\Scripts\python.exe -B .\bridge.py
```

Open http://127.0.0.1:8000/ for students or http://127.0.0.1:8000/app/admin.html
for the administrator. Verify a fresh login and logout. Use one local server
process. A restart ends administrator sessions. Student sessions use SQLite
and expire after 24 hours. The default database is medmentor.db in the project
root. MEDMENTOR_DB_PATH can select a separate database before startup.

The browser sends same-origin bearer tokens stored in sessionStorage. Scripts
running on that origin can read them. Do not expose this local development setup
publicly. College email screening checks the domain only. Account deactivation
revokes the student's current sessions.

### Offline tests

```powershell
.\venv\Scripts\python.exe -B -m unittest -v test_security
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
| get_lab_results | Displays returned measurements for the selected ID |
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