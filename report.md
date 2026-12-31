# 🏥 PROJECT REPORT: MedMentor — AI Clinical Tutor

## Day 1 web architecture

The local FastAPI web application uses SQLite. Student accounts use bcrypt,
role-specific signed access tokens and active database sessions. Administrator
login uses local private configuration and process-local sessions. See README.md
for the private setup, local startup and offline regression tests.

The browser calls FastAPI directly. Both FastAPI and the separate stdio MCP
server call the shared clinical tools. No MCP connection is implied by web
availability. The FHIR source is a public test server. Supply synthetic IDs only.
Missing patient records, empty lab results and unavailable services do not
produce sample records. Medication interaction checks are unavailable.
Quiz prompts are general reasoning exercises.

## Multilingual learning

English, Hindi and Kannada are selectable in the browser. Speech input uses
browser support. AI chat, translation and speech output may send content to
external services. Provider access, model compatibility and speech quality
require separate validation. No measured cost savings are claimed.

#### 1. Unicode-Based Language Detection
Instead of consuming expensive AI api calls to detect input language, `voice.py` runs a regex search using local Unicode ranges:
*   **Hindi Range:** `\u0900-\u097F`
*   **Kannada Range:** `\u0C80-\u0CFF`

#### 3. Indian Medical Vocabulary Mapping
Colloquial terminology used in Indian health centers (e.g. "Sugar", "BP", "Drip", "TB", "Chakkar", "Sakkare", "Jvara") is automatically pre-processed and normalized into clinical terms ("Diabetes Mellitus", "Hypertension", "Intravenous Infusion", "Tuberculosis", "Vertigo") before being sent to the AI.

### 📁 D. Frontend Interface & Typography Upgrade (`index.html`)
The frontend is constructed using pure HTML5 and Vanilla CSS. It features:
*   **Premium Fonts:** *Lora Serif* for the AI response prose (improving legibility of academic case files) and *Inter Sans* for the user input.
*   **Custom Markdown Renderer:** Parses standard markdown (`#`, `##`, `###`, `**`, `*`, `> blockquotes`, code blocks, lists) directly to clean HTML tags.
*   **Voice Control HUD:** Interactive microphone button that toggles recording states with a CSS pulsing ring.


## API notes

Student chat, speech, clinical tools, terms acceptance, verification and logout
require an active student token. Admin operations require a separate administrator
token. The web tool response has an available flag and a result string. Show the
unavailable state directly without asking the tutor to interpret it.

This project is for educational use with synthetic data. It is not validated
for clinical decisions or public deployment.
