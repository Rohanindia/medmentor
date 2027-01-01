from contextlib import asynccontextmanager
import base64
import io
import logging
import wave

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from groq import Groq
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from typing import Optional, List

from auth import (register_student, login_student, logout_student, get_all_sessions,
                  get_online_count, init_db, connection, active_student)
from admin import (admin_login, get_all_students, toggle_student_active, delete_student,
                   get_admin_stats, get_drug_checks)
from clinical import DRUG_UNAVAILABLE, interaction_request, run_tool
from colleges import validate_college_email, get_college_stats
from security import ROOT, Settings, decode_token
from voice import detect_language, get_medical_response_in_language, SUPPORTED_LANGUAGES


@asynccontextmanager
async def lifespan(app):
    settings = Settings.load()
    init_db(settings.db)
    app.state.settings = settings
    # Request URLs can contain personal data, including sandbox identifiers.
    for name in ("uvicorn.access", "httpx", "httpcore", "groq"):
        logging.getLogger(name).setLevel(logging.WARNING)
    client = Groq(api_key=settings.groq_key) if settings.groq_key else None
    app.state.groq = client
    try:
        yield
    finally:
        if client:
            client.close()


app = FastAPI(title="MedMentor Bridge", lifespan=lifespan)


@app.middleware("http")
async def same_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        return JSONResponse({"detail": "Cross-origin access denied."}, status_code=403)
    try:
        response = await call_next(request)
    except Exception:
        return JSONResponse({"detail": "Service unavailable."}, status_code=503)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse({"detail": "Invalid request."}, status_code=422)


def config(request: Request) -> Settings:
    return request.app.state.settings


def _claims(authorization, settings, role):
    parts = (authorization or "").split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        claims = decode_token(settings, parts[1], role)
        if claims:
            return claims
    raise HTTPException(401, "Sign in required.")


def require_student(authorization: str | None = Header(None), settings=Depends(config)):
    claims = _claims(authorization, settings, "student")
    student = active_student(settings.db, claims)
    if not student:
        raise HTTPException(401, "Sign in required.")
    return student


def require_admin(authorization: str | None = Header(None), settings=Depends(config)):
    return _claims(authorization, settings, "admin")


# ── Models ─────────────────────────────────────────────────────────────────
class ChatRequest(BaseModel):
    message        : str
    patient_context: Optional[str] = ""
    history        : List[dict] = Field(default_factory=list)
    difficulty     : Optional[str] = "intermediate"
    language       : Optional[str] = "english"   # 'english' | 'hindi' | 'kannada'

class VoiceChatRequest(BaseModel):
    message        : str
    language       : Optional[str] = "english"   # 'english' | 'hindi' | 'kannada'
    patient_context: Optional[str] = ""
    difficulty     : Optional[str] = "intermediate"
    student_id     : Optional[str] = None

class DetectLanguageRequest(BaseModel):
    text: str

class TTSRequest(BaseModel):
    text    : str
    language: Optional[str] = "hindi"   # 'hindi' | 'kannada'
    speaker : Optional[str] = None       # e.g. 'anushka', 'arvind' (Sarvam voices)

class ToolRequest(BaseModel):
    tool     : str
    arguments: dict = Field(default_factory=dict)

class RegisterRequest(BaseModel):
    full_name : str
    email     : str
    password  : str
    college   : str
    course    : str

class LoginRequest(BaseModel):
    email    : str
    password : str

class AdminLoginRequest(BaseModel):
    username : str
    password : str

class LogoutRequest(BaseModel):
    session_id: int | None = None


@app.post("/auth/register")
def register(req: RegisterRequest, settings=Depends(config)):
    return register_student(settings, req.full_name, req.email, req.password, req.college, req.course)


@app.post("/auth/login")
def login(req: LoginRequest, settings=Depends(config)):
    return login_student(settings, req.email, req.password)


@app.get("/auth/verify")
def verify(student=Depends(require_student)):
    return {"valid": True, "student": student}


@app.post("/auth/logout")
def logout(req: LogoutRequest | None = None, student=Depends(require_student), settings=Depends(config)):
    if req and req.session_id is not None and req.session_id != student["session_id"]:
        raise HTTPException(403, "Session mismatch.")
    return logout_student(settings.db, student)


class CollegeRequest(BaseModel):
    email: str


@app.post("/colleges/verify")
def verify_college(req: CollegeRequest):
    return validate_college_email(req.email)


@app.get("/colleges/stats")
async def college_stats():
    """Returns database stats"""
    return get_college_stats()

@app.get("/colleges/list")
async def list_colleges():
    from colleges import ALL_VERIFIED_COLLEGES
    colleges = [
        {"name": v["name"], "tier": v["tier"],
         "domain": k, "state": v.get("state", "")}
        for k, v in ALL_VERIFIED_COLLEGES.items()
    ]
    colleges.sort(key=lambda x: (x["tier"], x["name"]))
    return {"colleges": colleges, "total": len(colleges)}

class TermsRequest(BaseModel):
    email: str | None = None


@app.post("/terms/accept")
def accept_terms(req: TermsRequest | None = None, student=Depends(require_student),
                 settings=Depends(config)):
    if req and req.email is not None and req.email.strip().lower() != student["email"]:
        raise HTTPException(403, "Account mismatch.")
    with connection(settings.db) as conn:
        conn.execute(
            "INSERT INTO terms_acceptance (student_id, email, accepted_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
            (student["id"], student["email"]),
        )
    return {"status": "recorded"}


async def _multilingual(req, request):
    if not request.app.state.groq:
        raise HTTPException(503, "Tutor service unavailable.")
    try:
        return await run_in_threadpool(
            get_medical_response_in_language, question=req.message,
            language=(req.language or "english").lower().strip(),
            patient_context=req.patient_context or "", difficulty=req.difficulty or "intermediate",
            groq_client=request.app.state.groq,
        )
    except Exception:
        raise HTTPException(503, "Tutor service unavailable.") from None


@app.post("/chat")
async def chat(req: ChatRequest, request: Request, student=Depends(require_student)):
    if interaction_request(req.message):
        return {"available": False, "response": DRUG_UNAVAILABLE}
    settings = config(request)
    if not settings.groq_key:
        raise HTTPException(503, "Tutor service unavailable.")
    lang = (req.language or "english").lower().strip()
    if lang in ("hindi", "kannada"):
        result = await _multilingual(req, request)
        return {"response": result["response"], "language": lang,
                "english_question": result["english_question"]}

    system_prompt = f"""You are MedMentor — a friendly AI clinical tutor for medical students.
You explain complex medical concepts in simple, clear language.
You ask Socratic questions to guide students toward answers rather than giving them directly.
Difficulty level: {req.difficulty}
{"Patient context: " + req.patient_context if req.patient_context else ""}

Keep responses concise and educational. Use emojis occasionally to keep it engaging.
Always end with a follow-up question to deepen learning."""

    messages = [{"role": "system", "content": system_prompt}]

    for h in (req.history or [])[-8:]:
        role = "assistant" if h.get("role") == "ai" else "user"
        messages.append({"role": role, "content": str(h.get("content", ""))})

    messages.append({"role": "user", "content": req.message})

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.groq_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": "llama-3.3-70b-versatile",
                    "messages": messages,
                    "max_tokens": 500,
                    "temperature": 0.7
                }
            )
            r.raise_for_status()
            reply = r.json()["choices"][0]["message"]["content"]
            return {"response": reply}
    except Exception:
        raise HTTPException(503, "Tutor service unavailable.") from None


@app.post("/voice/chat")
async def voice_chat(req: VoiceChatRequest, request: Request, student=Depends(require_student)):
    if req.student_id is not None and req.student_id != str(student["id"]):
        raise HTTPException(403, "Account mismatch.")
    if interaction_request(req.message):
        return {"available": False, "response": DRUG_UNAVAILABLE, "language": req.language}
    result = await _multilingual(req, request)
    return {"response": result["response"], "language": result["detected_language"],
            "english_question": result["english_question"], "english_response": result["english_response"]}


@app.get("/voice/languages")
async def voice_languages():
    """Return list of all supported languages with metadata."""
    return {
        "languages":  SUPPORTED_LANGUAGES,
        "default":    "english",
        "supported":  [lang["code"] for lang in SUPPORTED_LANGUAGES]
    }


@app.post("/voice/detect-language")
async def voice_detect_language(req: DetectLanguageRequest, student=Depends(require_student)):
    """Detect whether a given text is Hindi, Kannada, or English."""
    detected = detect_language(req.text)
    lang_info = next(
        (lang for lang in SUPPORTED_LANGUAGES if lang["code"] == detected),
        SUPPORTED_LANGUAGES[0]
    )
    return {
        "detected":    detected,
        "language":    lang_info,
    }


def _speech_audio(payload) -> str:
    """Validate the single WAV returned for our single text input."""
    audios = payload.get("audios") if isinstance(payload, dict) else None
    if not isinstance(audios, list) or len(audios) != 1 or not isinstance(audios[0], str):
        raise ValueError("Invalid speech response")
    audio = audios[0]
    raw = base64.b64decode(audio, validate=True)
    with wave.open(io.BytesIO(raw), "rb") as stream:
        frames = stream.getnframes()
        size = frames * stream.getnchannels() * stream.getsampwidth()
        if not frames or not stream.getframerate() or len(stream.readframes(frames)) != size:
            raise ValueError("Incomplete speech audio")
    return audio


@app.post("/voice/tts")
async def voice_tts(req: TTSRequest, student=Depends(require_student), settings=Depends(config)):
    if not settings.sarvam_key:
        return {"success": False, "error": "Speech service unavailable.", "sarvam": False}

    lang_code_map = {"hindi": "hi-IN", "kannada": "kn-IN", "english": "en-IN"}
    # Default speakers per language — natural sounding Indian voices
    default_speaker = {
        "hindi"  : "anushka",   # female Hindi voice
        "kannada": "anushka",   # female Kannada voice
        "english": "anushka"
    }

    lang     = (req.language or "hindi").lower()
    lang_code = lang_code_map.get(lang, "hi-IN")
    speaker   = req.speaker or default_speaker.get(lang, "anushka")

    # Truncate to 500 chars — Sarvam TTS limit per call
    text = req.text.strip()[:500]
    if not text:
        return {"success": False, "error": "Empty text"}

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(
                "https://api.sarvam.ai/text-to-speech",
                headers={
                    "api-subscription-key": settings.sarvam_key,
                    "Content-Type": "application/json"
                },
                json={
                    "inputs"               : [text],
                    "target_language_code" : lang_code,
                    "speaker"              : speaker,
                    "model"                : "bulbul:v2",
                    "pitch"                : 0,
                    "pace"                 : 1.0,
                    "loudness"             : 1.0,
                    "speech_sample_rate"   : 22050,
                    "enable_preprocessing" : True
                }
            )
            if r.status_code == 200:
                audio = _speech_audio(r.json())
                return {
                    "success" : True,
                    "audio"   : audio,        # base64 WAV string
                    "format"  : "wav",
                    "language": lang,
                    "speaker" : speaker,
                    "sarvam"  : True
                }
    except Exception:
        pass
    return {"success": False, "error": "Speech service unavailable.", "sarvam": False}


@app.get("/voice/tts/status")
def tts_status(student=Depends(require_student), settings=Depends(config)):
    return {"sarvam_configured": bool(settings.sarvam_key), "model": "bulbul:v2",
            "languages": ["hi-IN", "kn-IN", "en-IN"]}


@app.post("/tool")
async def call_tool(req: ToolRequest, student=Depends(require_student)):
    return await run_tool(req.tool, req.arguments or {})


@app.post("/admin/login")
def admin_login_route(req: AdminLoginRequest, settings=Depends(config)):
    return admin_login(settings, req.username, req.password)


@app.get("/admin/verify")
def admin_verify(admin=Depends(require_admin)):
    return {"valid": True, "admin": {"username": admin["sub"], "role": "admin"}}


@app.post("/admin/logout")
def admin_logout(admin=Depends(require_admin), settings=Depends(config)):
    settings.admins.pop(admin["sid"], None)
    return {"success": True}


@app.get("/admin/stats")
def admin_stats(admin=Depends(require_admin), settings=Depends(config)):
    return get_admin_stats(settings.db)


@app.get("/admin/students")
def admin_students(admin=Depends(require_admin), settings=Depends(config)):
    students = get_all_students(settings.db)
    return {"success": True, "students": students, "count": len(students)}


@app.put("/admin/students/{student_id}/toggle")
def admin_toggle_student(student_id: int, admin=Depends(require_admin), settings=Depends(config)):
    return toggle_student_active(settings.db, student_id)


@app.delete("/admin/students/{student_id}")
def admin_delete_student(student_id: int, admin=Depends(require_admin), settings=Depends(config)):
    return delete_student(settings.db, student_id)


@app.get("/admin/drug-checks")
def admin_drug_checks(admin=Depends(require_admin), settings=Depends(config)):
    checks = get_drug_checks(settings.db)
    return {"success": True, "checks": checks, "count": len(checks)}


@app.get("/admin/sessions")
def admin_sessions(admin=Depends(require_admin), settings=Depends(config)):
    return {"success": True, "sessions": get_all_sessions(settings.db),
            "online_count": get_online_count(settings.db)}


app.mount("/app", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")


@app.get("/")
async def root():
    return RedirectResponse(url="/app/login.html")


@app.get("/health")
def health():
    return {"status": "ok", "drug_interactions": "unavailable"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False)
