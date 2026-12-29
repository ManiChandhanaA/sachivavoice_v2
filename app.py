"""SachivaVoice v2 — Telugu/English Voice AI Phone Helper for AP Sachivalayams.

Key v2 features:
- Natural everyday conversation + live Visakhapatnam/Pendurthi weather (Open-Meteo, no key)
- Smart AP Department categorisation & forwarding desk on every complaint/petition
- Wispr Flow-style Voice-to-Text dictation (/api/transcribe)
- Voice-to-Letter formal Telugu + English petition drafter (/api/draft-letter & /api/file-letter)
- Live voice complaint & escalation progress tracking (track_status intent)
- Strict Privacy Shield (blocks Aadhaar/PAN/OTP, discards raw audio immediately, masks phones/names)
- Explicit spoken consent ("Avunu / Yes") required before any APSHRC escalation
"""
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime
from typing import Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from seed_db import DB_PATH, init_and_seed

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY", "").strip()
SARVAM_BASE = "https://api.sarvam.ai"

# Rolling in-memory conversation context (never stores raw audio or blocked PII)
CONVO_HISTORY: list[dict] = []

# Smart AP Department Categorisation & Forwarding Desk Map
ROUTE_MAP = {
    "water": {
        "label_en": "Drinking Water",
        "label_te": "త్రాగునీరు",
        "desk": "Drinking Water / RWS Wing",
        "staff": "K. Suresh (Panchayat Secretary)",
        "sla_days": 3,
    },
    "garbage": {
        "label_en": "Sanitation & Garbage",
        "label_te": "పారిశుధ్యం & చెత్త సమస్య",
        "desk": "Sanitation / Panchayat Secretary",
        "staff": "K. Suresh (Panchayat Secretary)",
        "sla_days": 2,
    },
    "streetlight": {
        "label_en": "Streetlight / Electricity",
        "label_te": "వీధి దీపం / విద్యుత్",
        "desk": "Electrical / Energy Wing",
        "staff": "M. Padma (Digital Assistant)",
        "sla_days": 5,
    },
    "roads": {
        "label_en": "Roads & Drains",
        "label_te": "రోడ్లు & డ్రైనేజీ",
        "desk": "Engineering Assistant (Roads & Drains)",
        "staff": "K. Suresh (Panchayat Secretary)",
        "sla_days": 7,
    },
    "pension": {
        "label_en": "Pension / Welfare",
        "label_te": "పెన్షన్ / సంక్షేమం",
        "desk": "Dept #20 Welfare Assistant (NTR Bharosa)",
        "staff": "P. Lakshmi (Welfare Assistant)",
        "sla_days": 10,
    },
    "revenue": {
        "label_en": "Revenue / Certificates",
        "label_te": "రెవెన్యూ / సర్టిఫికేట్లు",
        "desk": "VRO / Revenue Certificates Desk",
        "staff": "R. Srinivas (VRO)",
        "sla_days": 7,
    },
    "apshrc": {
        "label_en": "Ignored / Unfair Denial",
        "label_te": "ఆలస్యం / అన్యాయం (APSHRC)",
        "desk": "PGRS / APSHRC Oversight Desk",
        "staff": "Senior Oversight Officer",
        "sla_days": 7,
    },
    "general": {
        "label_en": "General Civic Issue",
        "label_te": "సాధారణ గ్రామ సమస్య",
        "desk": "General Sachivalayam Helpdesk",
        "staff": "M. Padma (Digital Assistant)",
        "sla_days": 5,
    },
}

init_and_seed(force=False)

app = FastAPI(title="SachivaVoice API v2.1", version="2.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 4:
        return "******"
    return "*" * max(6, len(digits) - 4) + digits[-4:]


def detect_sensitive_pii(text: str) -> Optional[str]:
    if re.search(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)", text or ""):
        return "Aadhaar-like 12-digit number"
    if re.search(r"\b[A-Z]{5}\d{4}[A-Z]\b", (text or "").upper()):
        return "PAN number"
    if re.search(r"\b(otp|ఓటీపీ)\b", (text or "").lower()) and re.search(r"\b\d{4,6}\b", text or ""):
        return "OTP code"
    return None


def bump_stat(col: str, amount: int = 1) -> None:
    allowed = {
        "trips_saved",
        "audio_deleted_count",
        "masked_views_count",
        "anonymous_count",
        "pii_blocked_count",
    }
    if col not in allowed:
        return
    conn = get_conn()
    conn.execute(f"UPDATE stats SET {col} = {col} + ? WHERE id = 1", (amount,))
    conn.commit()
    conn.close()


def add_notification(ref_no: str, channel: str, msg_te: str, msg_en: str) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO notifications (ref_no, channel, message_te, message_en, created_at) VALUES (?, ?, ?, ?, ?)",
        (ref_no, channel, msg_te, msg_en, datetime.now().strftime("%Y-%m-%d %H:%M")),
    )
    conn.commit()
    conn.close()


def remember_turn(user_text: str, assistant_text: str) -> None:
    CONVO_HISTORY.append({"role": "user", "content": user_text[:500]})
    CONVO_HISTORY.append({"role": "assistant", "content": assistant_text[:500]})
    if len(CONVO_HISTORY) > 12:
        del CONVO_HISTORY[:-12]


def infer_route_key(text: str) -> str:
    lower = (text or "").lower()
    if any(k in lower for k in ["unfair", "ignored", "human rights", "apshrc", "bribe", "refuse", "twice", "రెండుసార్లు", "అన్యాయం", "పట్టించుకోవడం లేదు"]):
        return "apshrc"
    if any(k in lower for k in ["water", "tap", "borewell", "drinking", "leak", "నీరు", "నీళ్ళు", "నీళ్లు", "మంచినీరు", "త్రాగునీరు"]):
        return "water"
    if any(k in lower for k in ["garbage", "trash", "waste", "clean", "sanitation", "చెత్త", "పారిశుధ్యం"]):
        return "garbage"
    if any(k in lower for k in ["streetlight", "street light", "light", "lamp", "power", "current", "electricity", "దీపం", "కరెంట్", "విద్యుత్"]):
        return "streetlight"
    if any(k in lower for k in ["road", "pothole", "drain", "sewer", "gutter", "రోడ్డు", "డ్రైనేజీ", "గుంత"]):
        return "roads"
    if any(k in lower for k in ["pension", "bharosa", "welfare", "old age", "widow", "disability", "పెన్షన్", "భరోసా", "సంక్షేమం"]):
        return "pension"
    if any(k in lower for k in ["income", "caste", "residence", "certificate", "ration", "rice card", "ఆదాయ", "కుల", "నివాస", "రేషన్", "సర్టిఫికేట్"]):
        return "revenue"
    return "general"


async def fetch_live_weather() -> Optional[dict]:
    """Free Open-Meteo current weather for Pendurthi / Visakhapatnam (no API key needed)."""
    try:
        url = (
            "https://api.open-meteo.com/v1/forecast"
            "?latitude=17.80&longitude=83.20&current=temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m"
            "&timezone=Asia%2FKolkata"
        )
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(url)
            if r.status_code == 200:
                cur = r.json().get("current") or {}
                return {
                    "temp": cur.get("temperature_2m"),
                    "humidity": cur.get("relative_humidity_2m"),
                    "rain": cur.get("precipitation", 0),
                    "wind": cur.get("wind_speed_10m"),
                }
    except Exception as exc:
        print(f"[WEATHER WARN] {exc}")
    return None


def build_live_context() -> str:
    conn = get_conn()
    emps = conn.execute("SELECT role, name, status_today, return_note_en FROM employees ORDER BY id").fetchall()
    svcs = conn.execute("SELECT name_en, docs_en, sla_days FROM services ORDER BY id").fetchall()
    apps = conn.execute(
        "SELECT app_no, service_name, status, rejection_reason_en, missing_doc_en FROM applications ORDER BY id DESC LIMIT 6"
    ).fetchall()
    comps = conn.execute(
        "SELECT complaint_no, category, department_desk, landmark, ward, status, sla_days FROM complaints ORDER BY id DESC LIMIT 6"
    ).fetchall()
    conn.close()

    emp_lines = "\n".join(f"- {e['role']} ({e['name']}): {e['status_today']} — {e['return_note_en']}" for e in emps)
    svc_lines = "\n".join(f"- {s['name_en']}: Docs = {s['docs_en']} | SLA = {s['sla_days']} days" for s in svcs)
    app_lines = "\n".join(
        f"- {a['app_no']} ({a['service_name']}): {a['status']}"
        + (f" | Reason: {a['rejection_reason_en']} | Fix: {a['missing_doc_en']}" if a["rejection_reason_en"] else "")
        for a in apps
    )
    comp_lines = "\n".join(
        f"- {c['complaint_no']} ({c['category']} → {c['department_desk']}, {c['landmark']}): {c['status']} (SLA {c['sla_days']}d)"
        for c in comps
    )
    return (
        "LIVE SACHIVALAYAM RECORDS (Ward 4, Pendurthi, Visakhapatnam):\n"
        f"Staff Today:\n{emp_lines}\n\n"
        f"Services:\n{svc_lines}\n\n"
        f"Recent Applications:\n{app_lines}\n\n"
        f"Recent Categorised Complaints:\n{comp_lines}\n\n"
        "Office hours: 10 AM–5 PM working days (Mon–Sat, except public holidays)."
    )


# ---- Sarvam AI REST helpers ----

async def sarvam_stt(audio_bytes: bytes, filename: str, language: str, content_type: str = "") -> str:
    if not SARVAM_API_KEY:
        raise RuntimeError("SARVAM_API_KEY is not set in .env")
    headers = {"api-subscription-key": SARVAM_API_KEY}
    mime = (content_type or "").split(";")[0].strip()
    if not mime:
        mime = "audio/webm" if (filename or "").endswith(".webm") else "audio/wav"
    files = {"file": (filename or "utterance.webm", audio_bytes, mime)}
    data = {
        "model": "saaras:v4",
        "mode": "transcribe",
        "language_code": language if language in ("te-IN", "en-IN") else "te-IN",
    }
    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.post(f"{SARVAM_BASE}/speech-to-text", headers=headers, files=files, data=data)
        if r.status_code >= 400:
            print(f"[STT ERROR] {r.status_code}: {r.text[:200]}")
            raise RuntimeError(f"Sarvam STT error {r.status_code}: {r.text[:160]}")
        transcript = (r.json().get("transcript") or "").strip()
        print(f"[STT OK] {transcript}")
        return transcript


async def sarvam_translate(text: str, source_lang: str, target_lang: str) -> str:
    if not text.strip() or source_lang == target_lang or not SARVAM_API_KEY:
        return text
    headers = {"api-subscription-key": SARVAM_API_KEY, "Content-Type": "application/json"}
    body = {
        "input": text[:1900],
        "source_language_code": source_lang,
        "target_language_code": target_lang,
        "model": "sarvam-translate:v1",
        "mode": "formal",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(f"{SARVAM_BASE}/translate", headers=headers, json=body)
        if r.status_code >= 400:
            return text
        return (r.json().get("translated_text") or text).strip()


async def sarvam_tts(text: str, language: str) -> str:
    if not text.strip() or not SARVAM_API_KEY:
        return ""
    lang = language if language in ("te-IN", "en-IN") else "te-IN"
    headers = {"api-subscription-key": SARVAM_API_KEY, "Content-Type": "application/json"}
    attempts = [
        {"text": text[:1800], "target_language_code": lang, "model": "bulbul:v4-flash", "output_audio_codec": "mp3", "pace": 0.94},
        {"text": text[:1800], "language_code": lang, "model": "bulbul:v4-flash", "output_audio_codec": "mp3", "pace": 0.94},
        {"text": text[:1800], "target_language_code": lang, "model": "bulbul:v3", "output_audio_codec": "mp3", "pace": 0.94},
        {"text": text[:1800], "target_language_code": lang, "model": "bulbul:v4-flash", "output_audio_codec": "wav"},
    ]
    async with httpx.AsyncClient(timeout=25.0) as client:
        for i, body in enumerate(attempts, 1):
            try:
                r = await client.post(f"{SARVAM_BASE}/text-to-speech", headers=headers, json=body)
                if r.status_code == 200:
                    audios = r.json().get("audios") or []
                    b64 = "".join(audios)
                    if b64:
                        return b64
                else:
                    print(f"[TTS WARN #{i}] {r.status_code}: {r.text[:140]}")
            except Exception as exc:
                print(f"[TTS EXC #{i}] {exc}")
    return ""


async def sarvam_chat_text(messages: list[dict], max_tokens: int = 550, temperature: float = 0.45) -> Optional[str]:
    if not SARVAM_API_KEY:
        return None
    headers = {"api-subscription-key": SARVAM_API_KEY, "Content-Type": "application/json"}
    attempts = [
        (f"{SARVAM_BASE}/v2/chat/completions", "sarvam-105b-conversations"),
        (f"{SARVAM_BASE}/v1/chat/completions", "sarvam-105b-conversations"),
        (f"{SARVAM_BASE}/v1/chat/completions", "sarvam-105b"),
    ]
    async with httpx.AsyncClient(timeout=20.0) as client:
        for url, model in attempts:
            try:
                r = await client.post(
                    url,
                    headers=headers,
                    json={"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
                )
                if r.status_code == 200:
                    content = (r.json()["choices"][0]["message"].get("content") or "").strip()
                    if content:
                        return content
            except Exception as exc:
                print(f"[CHAT EXC] {model}: {exc}")
    return None


async def generate_natural_reply(user_text: str, language: str, extra_context: str = "") -> dict:
    live_context = build_live_context()
    system_prompt = (
        "You are SachivaVoice, a warm, friendly, human-sounding Telugu & English voice assistant for "
        "citizens in Pendurthi, Visakhapatnam, Andhra Pradesh.\n"
        "- You can happily chat about EVERYDAY topics too (greetings, weather, festivals, simple general knowledge, "
        "cooking, basic tips, small talk) AND answer AP Sachivalayam questions using the live records below.\n"
        "- Keep replies SHORT & spoken-phone friendly: 1–3 clear sentences max (no markdown, no bullets).\n"
        "- Never invent specific official case statuses not listed below, and never ask for Aadhaar, PAN, OTP, or bank numbers.\n"
        '- Respond STRICTLY in JSON: {"reply_te": "warm natural Telugu reply", "reply_en": "short matching English reply", "sms_text": "<=100 char note"}\n\n'
        f"{live_context}"
        + (f"\n\nEXTRA LIVE DATA:\n{extra_context}" if extra_context else "")
    )
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(CONVO_HISTORY[-6:])
    messages.append({"role": "user", "content": user_text})

    raw = await sarvam_chat_text(messages, max_tokens=500, temperature=0.5)
    if raw:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                p = json.loads(m.group(0))
                te = (p.get("reply_te") or "").strip()
                en = (p.get("reply_en") or "").strip()
                if te or en:
                    return {
                        "reply_te": te or await sarvam_translate(en, "en-IN", "te-IN"),
                        "reply_en": en or await sarvam_translate(te, "te-IN", "en-IN"),
                        "sms_text": (p.get("sms_text") or "SachivaVoice replied.").strip(),
                    }
            except json.JSONDecodeError:
                pass
        clean = raw.replace("```json", "").replace("```", "").strip()[:380]
        return {
            "reply_te": clean if language == "te-IN" else await sarvam_translate(clean, "en-IN", "te-IN"),
            "reply_en": clean if language != "te-IN" else await sarvam_translate(clean, "te-IN", "en-IN"),
            "sms_text": "SachivaVoice replied.",
        }

    return {
        "reply_te": "నమస్కారం! వాతావరణం, సాధారణ విషయాలు, సిబ్బంది వివరాలు, సర్టిఫికేట్లు లేదా గ్రామ సమస్య గురించి నన్ను అడగవచ్చు.",
        "reply_en": "Hello! You can ask me about weather, everyday questions, staff availability, certificates, or village complaints.",
        "sms_text": "SachivaVoice ready.",
    }


async def classify_intent(text: str) -> dict:
    lower = text.lower()
    if any(k in lower for k in ["weather", "rain", "temperature", "hot", "climate", "వాతావరణం", "వర్షం", "వేడి", "varsham"]):
        return {"intent": "weather"}

    if re.search(r"(GV|ESC)\d{4}-[A-Z0-9]{4}", text.upper()) or any(
        k in lower for k in ["track", "status of", "what happened to my complaint", "progress", "నా ఫిర్యాదు", "స్థితి"]
    ):
        m = re.search(r"(GV|ESC)\d{4}-[A-Z0-9]{4}", text.upper())
        return {"intent": "track_status", "ticket_no": m.group(0) if m else ""}

    if SARVAM_API_KEY:
        prompt = (
            "Classify this AP Sachivalayam caller request into strict JSON only with keys: "
            'intent ("check_availability"|"documents_timeline"|"rejection_reason"|"report_problem"|"escalate"|"track_status"|"chat"), '
            'role ("VRO"|"Welfare Assistant"|"Panchayat Secretary"|"Digital Assistant"|""), '
            'service ("Income Certificate"|"Caste Certificate"|"Residence Certificate"|"NTR Bharosa Pension"|"Rice Card (Ration)"|""), '
            'category ("water"|"garbage"|"streetlight"|"roads"|"pension"|"revenue"|"apshrc"|"general"), '
            'app_no (string or ""), ticket_no (string or ""), landmark (string or ""). '
            'Use "chat" for greetings, weather, everyday questions, small talk, office hours, or general info.\n'
            f"User said: {text}"
        )
        raw = await sarvam_chat_text([{"role": "user", "content": prompt}], max_tokens=220, temperature=0.0)
        if raw:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    if parsed.get("intent"):
                        return parsed
                except json.JSONDecodeError:
                    pass

    intent = "chat"
    if any(k in lower for k in ["reject", "తిరస్క", "enduku", "ఎందుకు", "cancel"]):
        intent = "rejection_reason"
    elif any(k in lower for k in ["unfair", "ignored", "twice", "refuse", "escalat", "human rights", "apshrc", "పట్టించుకోవడం లేదు", "అన్యాయం", "రెండుసార్లు"]):
        intent = "escalate"
    elif any(k in lower for k in ["garbage", "చెత్త", "water", "నీరు", "నీళ్ళు", "నీళ్లు", "streetlight", "light", "దీపం", "drain", "road", "రోడ్డు", "గుంత"]):
        intent = "report_problem"
    elif any(k in lower for k in ["vro", "welfare", "secretary", "present", "available", "leave", "ఉన్నారా", "సెలవు"]):
        intent = "check_availability"
    elif any(k in lower for k in ["certificate", "income", "caste", "residence", "pension", "ration", "rice", "document", "పత్రం", "పెన్షన్"]):
        intent = "documents_timeline"

    app_match = re.search(r"GSWS\d{4}-\d{6}", text.upper())
    return {
        "intent": intent,
        "role": "VRO" if "vro" in lower else ("Welfare Assistant" if "welfare" in lower or "pension" in lower else ""),
        "service": "Income Certificate" if "income" in lower else "",
        "category": infer_route_key(text),
        "app_no": app_match.group(0) if app_match else "",
        "ticket_no": "",
        "landmark": "",
    }


async def process_dialog_turn(
    user_text: str,
    language: str,
    app_no_hint: str = "",
    citizen_name: str = "Lakshmamma K.",
    phone: str = "9876544321",
    ward: str = "Ward 4, Pendurthi",
    escalation_stage: str = "",
    is_anonymous: bool = True,
) -> dict:
    # 1. Privacy Shield — always runs first in code
    pii = detect_sensitive_pii(user_text)
    if pii:
        bump_stat("pii_blocked_count", 1)
        reply_te = "దయచేసి కాల్‌లో ఆధార్, పాన్ లేదా ఓటీపీ నంబర్లు చెప్పకండి. వాటిని మేము సేవ్ చేయలేదు. కేవలం మీ అప్లికేషన్ నంబర్ మాత్రమే చెప్పండి."
        reply_en = f"Privacy Shield blocked a {pii}. We did not save it. Please share only your application number."
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": "[REDACTED BY PRIVACY SHIELD]",
            "intent": "privacy_blocked",
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": "Privacy Shield: Sensitive ID was NOT saved.",
            "escalation_stage": escalation_stage,
            "privacy_alert": True,
        }

    # 2. Spoken Consent Gate for APSHRC escalation
    if escalation_stage == "awaiting_consent":
        lower = user_text.lower()
        yes_words = ["yes", "avunu", "sare", "okay", "ok", "అవును", "సరే", "హా"]
        no_words = ["no", "ledu", "vaddu", "వద్దు", "లేదు", "cancel"]
        if any(w in lower for w in yes_words) and not any(w in lower for w in no_words):
            ticket_no = f"ESC2026-{uuid.uuid4().hex[:4].upper()}"
            conn = get_conn()
            conn.execute(
                """
                INSERT INTO escalations
                (ticket_no, app_no, citizen_name, phone, ward, summary_te, summary_en, is_anonymous, consent_given, target_desk, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'PGRS / APSHRC Oversight Desk', 'escalated', ?)
                """,
                (
                    ticket_no,
                    app_no_hint or "GSWS2026-000123",
                    citizen_name or "Protected Caller",
                    phone or "9876544321",
                    ward,
                    "పత్రాలు సమర్పించినప్పటికీ తిరస్కరణ / ఆలస్యం జరిగింది. సీనియర్ అధికారి పరిశీలనకు పంపబడింది.",
                    "Repeated rejection/delay reported after submitting documents. Forwarded to senior oversight desk after spoken consent.",
                    1 if is_anonymous else 0,
                    datetime.now().strftime("%Y-%m-%d %H:%M"),
                ),
            )
            conn.commit()
            conn.close()
            if is_anonymous:
                bump_stat("anonymous_count", 1)
            bump_stat("trips_saved", 1)
            reply_te = f"ధన్యవాదాలు. మీ ఫిర్యాదు టికెట్ {ticket_no} గా నమోదై PGRS / APSHRC సీనియర్ అధికారి డెస్క్‌కు పంపబడింది. మీ పేరు స్థానిక సిబ్బందికి కనిపించదు."
            reply_en = f"Thank you. Ticket {ticket_no} filed and forwarded to PGRS / APSHRC Oversight. Your name is hidden locally."
            sms = f"SachivaVoice: {ticket_no} → APSHRC Oversight. Masked locally."
            add_notification(ticket_no, "SMS", reply_te, sms)
            remember_turn(user_text, reply_en)
            audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
            return {
                "transcript": user_text,
                "intent": "escalated",
                "category_label": "Ignored / Unfair Denial",
                "forwarded_to": "PGRS / APSHRC Oversight Desk",
                "reply_te": reply_te,
                "reply_en": reply_en,
                "reply_audio_base64": audio_b64,
                "sms_text": sms,
                "escalation_stage": "",
                "ticket_no": ticket_no,
            }
        reply_te = "సరే, ఎటువంటి ఫిర్యాదు నమోదు చేయలేదు. ఇంకా ఏమైనా సహాయం కావాలా?"
        reply_en = "Okay, nothing was filed. Need anything else?"
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": "escalation_cancelled",
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": "No escalation filed (consent not given).",
            "escalation_stage": "",
        }

    # 3. Classify intent
    info = await classify_intent(user_text)
    intent = info.get("intent", "chat")

    # 3a. Live Weather
    if intent == "weather":
        w = await fetch_live_weather()
        if w and w.get("temp") is not None:
            reply_te = f"పెందుర్తి, విశాఖపట్నంలో ప్రస్తుతం ఉష్ణోగ్రత {w['temp']}°C ఉంది. తేమ {w['humidity']}%, వర్షం {w['rain']} మి.మీ. గాలి వేగం గంటకు {w['wind']} కి.మీ."
            reply_en = f"Right now in Pendurthi, Visakhapatnam it's {w['temp']}°C with {w['humidity']}% humidity, {w['rain']} mm rain, and {w['wind']} km/h wind."
            sms = f"Weather (Pendurthi): {w['temp']}C, {w['humidity']}% humidity, {w['rain']}mm rain."
        else:
            extra = "Live weather service couldn't be reached right now — tell the caller politely."
            res = await generate_natural_reply(user_text, language, extra_context=extra)
            reply_te, reply_en, sms = res["reply_te"], res["reply_en"], res["sms_text"]
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": "weather",
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": sms,
            "escalation_stage": "",
        }

    # 3b. Live Complaint / Escalation Tracking
    if intent == "track_status":
        ticket = (info.get("ticket_no") or "").upper()
        conn = get_conn()
        comp = (
            conn.execute("SELECT * FROM complaints WHERE UPPER(complaint_no) = ? LIMIT 1", (ticket,)).fetchone()
            if ticket
            else conn.execute("SELECT * FROM complaints ORDER BY id DESC LIMIT 1").fetchone()
        )
        esc = (
            conn.execute("SELECT * FROM escalations WHERE UPPER(ticket_no) = ? LIMIT 1", (ticket,)).fetchone()
            if ticket.startswith("ESC")
            else None
        )
        conn.close()
        if esc:
            reply_te = f"మీ ఎస్కలేషన్ టికెట్ {esc['ticket_no']} ప్రస్తుతం '{esc['status']}' స్థితిలో {esc['target_desk']} వద్ద పరిశీలనలో ఉంది."
            reply_en = f"Escalation {esc['ticket_no']} is currently '{esc['status']}' with {esc['target_desk']}."
            sms = f"{esc['ticket_no']}: {esc['status']} @ {esc['target_desk']}"
            cat_lbl, fwd = "Ignored / Unfair Denial", esc["target_desk"]
        elif comp:
            st_te = "పరిష్కరించబడింది (ఫోటో ఆధారం సిద్ధం)" if comp["status"] == "resolved" else f"పరిశీలనలో ఉంది (SLA: {comp['sla_days']} రోజులు)"
            reply_te = f"మీ ఫిర్యాదు {comp['complaint_no']} ({comp['category']}) {comp['department_desk']} కు పంపబడింది. ప్రస్తుత స్థితి: {st_te}."
            reply_en = f"Complaint {comp['complaint_no']} ({comp['category']}) is assigned to {comp['department_desk']}. Status: {comp['status']} (SLA: {comp['sla_days']} days)."
            sms = f"{comp['complaint_no']}: {comp['status']} → {comp['department_desk']}"
            cat_lbl, fwd = comp["category"], comp["department_desk"]
        else:
            reply_te = "ప్రస్తుతం మీ నంబర్‌పై ఎటువంటి ఫిర్యాదులు కనిపించలేదు. కొత్త ఫిర్యాదు నమోదు చేయమంటారా?"
            reply_en = "No matching complaint found yet. Would you like me to draft and file one?"
            sms = "No ticket found."
            cat_lbl, fwd = "", ""
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": "track_status",
            "category_label": cat_lbl,
            "forwarded_to": fwd,
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": sms,
            "escalation_stage": "",
        }

    conn = get_conn()
    if intent == "check_availability":
        role = info.get("role") or "VRO"
        row = conn.execute("SELECT * FROM employees WHERE sachivalayam_id = 1 AND role LIKE ? LIMIT 1", (f"%{role}%",)).fetchone()
        svc_name = info.get("service") or ""
        svc = conn.execute("SELECT * FROM services WHERE name_en = ? LIMIT 1", (svc_name,)).fetchone() if svc_name else None
        conn.close()
        bump_stat("trips_saved", 1)
        if row:
            reply_te = f"{row['role']} గారు ({row['name']}) ఈరోజు: {row['return_note_te']}"
            reply_en = f"{row['role']} ({row['name']}): {row['return_note_en']}"
            if svc:
                reply_te += f" {svc['name_te']} కోసం: {svc['docs_te']} సుమారు {svc['sla_days']} రోజుల్లో పూర్తవుతుంది."
                reply_en += f" For {svc['name_en']}: {svc['docs_en']} SLA: {svc['sla_days']} days."
        else:
            reply_te = "సచివాలయంలో సిబ్బంది వివరాలు అందుబాటులో ఉన్నాయి."
            reply_en = "Staff status is available on the dashboard."
        sms = f"SachivaVoice: {role} status checked."
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": intent,
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": sms,
            "escalation_stage": "",
        }

    if intent == "documents_timeline":
        svc_name = info.get("service") or "Income Certificate"
        svc = conn.execute("SELECT * FROM services WHERE name_en = ? LIMIT 1", (svc_name,)).fetchone()
        conn.close()
        bump_stat("trips_saved", 1)
        reply_te = f"{svc['name_te']} కోసం: {svc['docs_te']} సుమారు {svc['sla_days']} రోజుల్లో వస్తుంది."
        reply_en = f"For {svc['name_en']}: {svc['docs_en']} Expected timeline: {svc['sla_days']} days."
        sms = f"SachivaVoice: {svc['name_en']} (~{svc['sla_days']} days)."
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": intent,
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": sms,
            "escalation_stage": "",
        }

    if intent == "rejection_reason":
        app_no = info.get("app_no") or app_no_hint or "GSWS2026-000123"
        row = conn.execute("SELECT * FROM applications WHERE app_no = ? LIMIT 1", (app_no,)).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM applications WHERE status = 'rejected' LIMIT 1").fetchone()
        conn.close()
        bump_stat("trips_saved", 1)
        if row and row["status"] == "rejected":
            reason_te = row["missing_doc_te"] or await sarvam_translate(row["rejection_reason_en"], "en-IN", "te-IN")
            reply_te = f"మీ దరఖాస్తు {row['app_no']} తిరస్కరణ కారణం: {reason_te}. సరిచేసి మళ్ళీ ఇవ్వండి."
            reply_en = f"Application {row['app_no']} rejected: {row['rejection_reason_en']} Fix: {row['missing_doc_en']}"
            sms = f"{row['app_no']} rejected. Fix: {row['missing_doc_en']}"
        else:
            reply_te = "మీ దరఖాస్తు ప్రస్తుతం పరిశీలనలో ఉంది."
            reply_en = "Your application is currently in review."
            sms = f"{app_no} is in review."
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": intent,
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": sms,
            "escalation_stage": "",
        }

    if intent == "report_problem":
        key = info.get("category") if info.get("category") in ROUTE_MAP else infer_route_key(user_text)
        route = ROUTE_MAP.get(key, ROUTE_MAP["general"])
        comp_no = f"GV2026-{uuid.uuid4().hex[:4].upper()}"
        landmark = info.get("landmark") or "Main Street, Pendurthi"
        desc_en = await sarvam_translate(user_text, "te-IN", "en-IN") if language == "te-IN" else user_text
        conn.execute(
            """
            INSERT INTO complaints
            (complaint_no, category, landmark, ward, description_te, description_en, phone, status, sla_days, photo_url, department_desk, assigned_staff, letter_body, created_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, '', ?, ?, '', ?, '')
            """,
            (
                comp_no,
                key,
                landmark,
                ward,
                user_text,
                desc_en,
                phone,
                route["sla_days"],
                route["desk"],
                route.get("staff", "M. Padma (Digital Assistant)"),
                datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        conn.commit()
        conn.close()
        bump_stat("trips_saved", 1)
        reply_te = f"మీ {route['label_te']} ఫిర్యాదు {comp_no} గా నమోదై, '{route['desk']}' విభాగానికి పంపబడింది. SLA: {route['sla_days']} రోజులు."
        reply_en = f"Categorised as {route['label_en']} → forwarded to {route['desk']}. Ticket {comp_no} logged (SLA: {route['sla_days']} days)."
        sms = f"{comp_no}: {route['label_en']} → {route['desk']}"
        add_notification(comp_no, "VOICE+SMS", reply_te, sms)
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": intent,
            "category_label": route["label_en"],
            "forwarded_to": route["desk"],
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": sms,
            "escalation_stage": "",
        }

    if intent == "escalate":
        conn.close()
        reply_te = "ఆలస్యం గురించి విచారం వ్యక్తం చేస్తున్నాము. దీనిని 'PGRS / APSHRC సీనియర్ అధికారి' డెస్క్‌కు మీ పేరు స్థానికంగా దాచి పంపడానికి మీకు ఓకేనా? 'అవును' లేదా 'సరే' అని చెప్పండి."
        reply_en = "Sorry for the delay. May I forward this escalation to PGRS / APSHRC Oversight with your name hidden locally? Please say 'Yes' or 'No'."
        remember_turn(user_text, reply_en)
        audio_b64 = await sarvam_tts(reply_te if language == "te-IN" else reply_en, language)
        return {
            "transcript": user_text,
            "intent": "escalate_consent",
            "category_label": "Ignored / Unfair Denial",
            "forwarded_to": "PGRS / APSHRC Oversight Desk (awaiting YES)",
            "reply_te": reply_te,
            "reply_en": reply_en,
            "reply_audio_base64": audio_b64,
            "sms_text": "Waiting for spoken consent before forwarding.",
            "escalation_stage": "awaiting_consent",
        }

    conn.close()
    chat_res = await generate_natural_reply(user_text, language)
    remember_turn(user_text, chat_res["reply_en"])
    audio_b64 = await sarvam_tts(chat_res["reply_te"] if language == "te-IN" else chat_res["reply_en"], language)
    return {
        "transcript": user_text,
        "intent": "chat",
        "reply_te": chat_res["reply_te"],
        "reply_en": chat_res["reply_en"],
        "reply_audio_base64": audio_b64,
        "sms_text": chat_res["sms_text"],
        "escalation_stage": "",
    }


# ---- API Endpoints ----

@app.get("/api/health")
def health():
    return {"status": "ok", "sarvam_key_set": bool(SARVAM_API_KEY), "privacy_shield": "active", "version": "2.0"}


@app.post("/api/transcribe")
async def transcribe_only(audio: UploadFile = File(...), language: str = Form("te-IN")):
    raw_bytes = await audio.read()
    try:
        if len(raw_bytes) < 500:
            raise HTTPException(status_code=400, detail="Recording too short. Speak 1–2 seconds and tap Stop.")
        if len(raw_bytes) > 10 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Recording too long. Keep under 30 seconds.")
        transcript = await sarvam_stt(raw_bytes, audio.filename or "dictation.webm", language, audio.content_type or "")
        if not transcript:
            raise HTTPException(status_code=400, detail="Didn't catch any speech. Try again.")
        pii = detect_sensitive_pii(transcript)
        if pii:
            bump_stat("pii_blocked_count", 1)
            return {"transcript": "", "privacy_alert": True, "message": f"Privacy Shield blocked a {pii}. Not inserted."}
        return {"transcript": transcript, "privacy_alert": False}
    finally:
        del raw_bytes
        bump_stat("audio_deleted_count", 1)


class DraftLetterIn(BaseModel):
    text: str
    language: str = "te-IN"
    ward: str = "Ward 4, Pendurthi"
    is_anonymous: bool = True


@app.post("/api/draft-letter")
async def draft_letter(payload: DraftLetterIn):
    """Auto-categorise the caller's spoken/typed issue and draft a formal Telugu + English petition letter."""
    text = (payload.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Please speak or enter your problem first.")
    pii = detect_sensitive_pii(text)
    if pii:
        bump_stat("pii_blocked_count", 1)
        return {"privacy_alert": True, "message": f"Privacy Shield blocked a {pii}. Never put Aadhaar/PAN/OTP in a letter."}

    key = infer_route_key(text)
    route = ROUTE_MAP[key]
    today = datetime.now().strftime("%d %b %Y")
    sender = f"Protected Citizen — {payload.ward}" if payload.is_anonymous else f"Lakshmamma K. ({payload.ward})"

    prompt = (
        f"Draft a short, respectful, formal AP government grievance petition letter from a citizen based on their words below.\n"
        f"Category: {route['label_en']}\n"
        f"Addressed To: {route['desk']}, Pendurthi, Visakhapatnam\n"
        f"From: {sender}\n"
        f"Date: {today}\n"
        f"Citizen's issue: {text}\n\n"
        "Never include Aadhaar, PAN, OTP, or bank numbers.\n"
        'Return STRICT JSON only: {"subject_en": "...", "letter_te": "complete formal Telugu letter with To, Subject, Body, Thank you, From", "letter_en": "matching formal English letter"}'
    )
    raw = await sarvam_chat_text([{"role": "user", "content": prompt}], max_tokens=700, temperature=0.3)
    letter_te, letter_en, subject_en = "", "", f"Request for action on {route['label_en']}"
    if raw:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                p = json.loads(m.group(0))
                subject_en = (p.get("subject_en") or subject_en).strip()
                letter_te = (p.get("letter_te") or "").strip()
                letter_en = (p.get("letter_en") or "").strip()
            except json.JSONDecodeError:
                pass
    if not letter_en:
        letter_en = (
            f"Date: {today}\nTo: {route['desk']}, Pendurthi\nSubject: {subject_en}\n\n"
            f"Respected Sir/Madam,\nI would like to bring to your attention the following issue: {text}\n"
            f"Kindly inspect and resolve this at the earliest.\n\nThank you,\n{sender}"
        )
    if not letter_te:
        letter_te = (
            f"తేదీ: {today}\nకు: {route['desk']}, పెందుర్తి\nవిషయం: {route['label_te']} గురించి వినతిపత్రం\n\n"
            f"గౌరవనీయులైన అధికారి గారికి,\nమా ప్రాంతంలో ఈ సమస్యను మీ దృష్టికి తీసుకువస్తున్నాము: {text}\n"
            f"దయచేసి త్వరగా పరిశీలించి పరిష్కరించగలరని కోరుతున్నాము.\n\nధన్యవాదాలు,\n{sender}"
        )
    return {
        "privacy_alert": False,
        "category_key": key,
        "category_label": route["label_en"],
        "category_te": route["label_te"],
        "forwarded_to": route["desk"],
        "sla_days": route["sla_days"],
        "subject_en": subject_en,
        "letter_te": letter_te,
        "letter_en": letter_en,
        "original_text": text,
    }


class FileLetterIn(BaseModel):
    category_key: str
    subject_en: str
    letter_te: str
    letter_en: str
    original_text: str = ""
    ward: str = "Ward 4, Pendurthi"
    phone: str = "9876544321"
    citizen_name: str = "Lakshmamma K."
    is_anonymous: bool = True


@app.post("/api/file-letter")
async def file_letter(payload: FileLetterIn):
    """Save the reviewed & approved formal petition letter as a tracked ticket & forward to the right desk."""
    key = payload.category_key if payload.category_key in ROUTE_MAP else "general"
    route = ROUTE_MAP[key]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    if key == "apshrc":
        ticket_no = f"ESC2026-{uuid.uuid4().hex[:4].upper()}"
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO escalations
            (ticket_no, app_no, citizen_name, phone, ward, summary_te, summary_en, is_anonymous, consent_given, target_desk, status, created_at)
            VALUES (?, 'GSWS2026-000123', ?, ?, ?, ?, ?, ?, 1, ?, 'escalated', ?)
            """,
            (ticket_no, payload.citizen_name, payload.phone, payload.ward, payload.letter_te[:400], payload.letter_en[:400], 1 if payload.is_anonymous else 0, route["desk"], now_str),
        )
        conn.commit()
        conn.close()
        if payload.is_anonymous:
            bump_stat("anonymous_count", 1)
    else:
        ticket_no = f"GV2026-{uuid.uuid4().hex[:4].upper()}"
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO complaints
            (complaint_no, category, landmark, ward, description_te, description_en, phone, status, sla_days, photo_url, department_desk, assigned_staff, letter_body, created_at, resolved_at)
            VALUES (?, ?, 'Pendurthi Ward 4', ?, ?, ?, ?, 'open', ?, '', ?, ?, ?, ?, '')
            """,
            (ticket_no, key, payload.ward, payload.original_text or payload.subject_en, payload.subject_en, payload.phone, route["sla_days"], route["desk"], route.get("staff", "M. Padma (Digital Assistant)"), payload.letter_en, now_str),
        )
        conn.commit()
        conn.close()

    bump_stat("trips_saved", 1)
    msg_te = f"మీ వినతిపత్రం {ticket_no} గా నమోదై '{route['desk']}' కు పంపబడింది. మీ పురోగతిని ఎప్పుడైనా ఫోన్‌లో అడిగి తెలుసుకోవచ్చు."
    msg_en = f"Petition filed as {ticket_no} and forwarded to {route['desk']} (SLA: {route['sla_days']} days)."
    add_notification(ticket_no, "LETTER+SMS", msg_te, msg_en)
    audio_b64 = await sarvam_tts(msg_te, "te-IN")
    return {
        "ok": True,
        "ticket_no": ticket_no,
        "forwarded_to": route["desk"],
        "category_label": route["label_en"],
        "message_te": msg_te,
        "message_en": msg_en,
        "audio_base64": audio_b64,
    }


@app.post("/api/voice")
async def handle_voice(
    audio: UploadFile = File(...),
    language: str = Form("te-IN"),
    app_no: str = Form(""),
    citizen_name: str = Form("Lakshmamma K."),
    phone: str = Form("9876544321"),
    ward: str = Form("Ward 4, Pendurthi"),
    escalation_stage: str = Form(""),
    is_anonymous: bool = Form(True),
):
    raw_bytes = await audio.read()
    try:
        if len(raw_bytes) < 500:
            raise HTTPException(status_code=400, detail="Recording too short. Tap to start, speak 2–3 seconds, then tap Stop.")
        if len(raw_bytes) > 10 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Recording too long. Keep under 30 seconds.")
        transcript = await sarvam_stt(raw_bytes, audio.filename or "utterance.webm", language, audio.content_type or "")
        if not transcript:
            raise HTTPException(status_code=400, detail="Didn't catch any speech. Please try again.")
        return await process_dialog_turn(
            user_text=transcript,
            language=language,
            app_no_hint=app_no,
            citizen_name=citizen_name,
            phone=phone,
            ward=ward,
            escalation_stage=escalation_stage,
            is_anonymous=is_anonymous,
        )
    finally:
        del raw_bytes
        bump_stat("audio_deleted_count", 1)


class TextTurnIn(BaseModel):
    text: str
    language: str = "te-IN"
    app_no: str = ""
    citizen_name: str = "Lakshmamma K."
    phone: str = "9876544321"
    ward: str = "Ward 4, Pendurthi"
    escalation_stage: str = ""
    is_anonymous: bool = True


@app.post("/api/text")
async def handle_text(payload: TextTurnIn):
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Please enter or speak a message.")
    return await process_dialog_turn(
        user_text=payload.text.strip(),
        language=payload.language,
        app_no_hint=payload.app_no,
        citizen_name=payload.citizen_name,
        phone=payload.phone,
        ward=payload.ward,
        escalation_stage=payload.escalation_stage,
        is_anonymous=payload.is_anonymous,
    )


class LoginIn(BaseModel):
    role: str  # "staff" or "oversight"
    staff_title: str = "All"
    username: str
    password: str


@app.post("/api/login")
def demo_login(payload: LoginIn):
    """Demo role-based login for Staff & Oversight desks (Phone tab stays open for citizens)."""
    u = payload.username.strip().lower()
    p = payload.password.strip()
    if payload.role == "staff" and u == "staff" and p == "sv2026":
        return {"ok": True, "role": "staff", "display_name": f"Staff ({payload.staff_title})", "staff_title": payload.staff_title}
    if payload.role == "oversight" and u == "oversight" and p == "apshrc2026":
        return {"ok": True, "role": "oversight", "display_name": "Senior Oversight Officer (APSHRC)", "staff_title": "All"}
    raise HTTPException(status_code=401, detail="Invalid demo username or password.")


class ComplaintStatusIn(BaseModel):
    status: str  # "open", "in_progress", "resolved"


@app.patch("/api/complaints/{comp_id}/status")
def update_complaint_status(comp_id: int, body: ComplaintStatusIn):
    if body.status not in ("open", "in_progress", "resolved"):
        raise HTTPException(status_code=400, detail="Invalid status")
    conn = get_conn()
    row = conn.execute("SELECT * FROM complaints WHERE id = ?", (comp_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Complaint not found")
    conn.execute("UPDATE complaints SET status = ? WHERE id = ?", (body.status, comp_id))
    conn.commit()
    conn.close()
    st_te = {"open": "నమోదైంది", "in_progress": "పని జరుగుతోంది (In Progress)", "resolved": "పరిష్కరించబడింది"}.get(body.status, body.status)
    add_notification(row["complaint_no"], "STATUS", f"మీ ఫిర్యాదు {row['complaint_no']} స్థితి: {st_te}", f"{row['complaint_no']} marked {body.status}.")
    return {"ok": True, "status": body.status}


@app.get("/api/employees")
def list_employees():
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM employees ORDER BY id").fetchall()]
    conn.close()
    return rows


class EmployeeUpdate(BaseModel):
    status_today: str


@app.patch("/api/employees/{emp_id}")
def update_employee(emp_id: int, body: EmployeeUpdate):
    notes = {
        "present": ("ఈరోజు కార్యాలయంలో అందుబాటులో ఉన్నారు.", "Available at office today."),
        "on_leave": ("ఈరోజు సెలవులో ఉన్నారు. రేపు ఉదయం 10 గంటలకు వస్తారు.", "On leave today. Back tomorrow at 10 AM."),
        "field_visit": ("ఫీల్డ్ విజిట్‌లో ఉన్నారు. మధ్యాహ్నం 3 గంటలకు వస్తారు.", "On field visit. Available after 3 PM."),
    }
    if body.status_today not in notes:
        raise HTTPException(status_code=400, detail="Invalid status")
    te, en = notes[body.status_today]
    conn = get_conn()
    conn.execute(
        "UPDATE employees SET status_today = ?, return_note_te = ?, return_note_en = ?, updated_at = ? WHERE id = ?",
        (body.status_today, te, en, datetime.now().strftime("%Y-%m-%d %H:%M"), emp_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "status_today": body.status_today}


@app.get("/api/applications")
def list_applications():
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM applications ORDER BY id DESC").fetchall()]
    conn.close()
    bump_stat("masked_views_count", 1)
    for r in rows:
        r["phone_masked"] = mask_phone(r["phone"])
        r.pop("phone", None)
        submitted = datetime.strptime(r["submitted_on"], "%Y-%m-%d %H:%M")
        r["is_overdue"] = (datetime.now() - submitted).days > r["sla_days"] and r["status"] in ("pending", "rejected")
    return rows


@app.patch("/api/applications/{app_no}/ready")
async def mark_ready(app_no: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM applications WHERE app_no = ?", (app_no,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Application not found")
    conn.execute("UPDATE applications SET status = 'ready', updated_at = ? WHERE app_no = ?", (datetime.now().strftime("%Y-%m-%d %H:%M"), app_no))
    conn.commit()
    conn.close()
    msg_te = f"శుభవార్త! మీ {row['service_name']} ({app_no}) సిద్ధంగా ఉంది. దయచేసి మీ సచివాలయం నుండి సేకరించండి."
    msg_en = f"Good news! Your {row['service_name']} ({app_no}) is ready for pickup."
    add_notification(app_no, "VOICE+SMS", msg_te, msg_en)
    audio_b64 = await sarvam_tts(msg_te, "te-IN")
    return {"ok": True, "message_te": msg_te, "message_en": msg_en, "audio_base64": audio_b64}


@app.get("/api/complaints")
def list_complaints():
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM complaints ORDER BY id DESC").fetchall()]
    conn.close()
    for r in rows:
        r["phone_masked"] = mask_phone(r["phone"])
        r.pop("phone", None)
        rt = ROUTE_MAP.get(r["category"], ROUTE_MAP["general"])
        if not r.get("department_desk"):
            r["department_desk"] = rt["desk"]
        if not r.get("assigned_staff"):
            r["assigned_staff"] = rt.get("staff", "M. Padma (Digital Assistant)")
    return rows


@app.post("/api/complaints/{comp_id}/resolve")
async def resolve_complaint(comp_id: int, photo: Optional[UploadFile] = File(None)):
    conn = get_conn()
    row = conn.execute("SELECT * FROM complaints WHERE id = ?", (comp_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Complaint not found")
    photo_url = row["photo_url"] or ""
    if photo and photo.filename:
        ext = os.path.splitext(photo.filename)[1].lower() or ".jpg"
        safe_name = f"proof_{comp_id}_{uuid.uuid4().hex[:6]}{ext}"
        with open(os.path.join(UPLOAD_DIR, safe_name), "wb") as f:
            f.write(await photo.read())
        photo_url = f"/uploads/{safe_name}"
    conn.execute("UPDATE complaints SET status = 'resolved', photo_url = ?, resolved_at = ? WHERE id = ?", (photo_url, datetime.now().strftime("%Y-%m-%d %H:%M"), comp_id))
    conn.commit()
    conn.close()
    msg_te = f"మీ సమస్య ({row['complaint_no']}) పరిష్కరించబడింది. ఫోటో ఆధారం జతచేయబడింది."
    msg_en = f"Complaint {row['complaint_no']} resolved with photo proof."
    add_notification(row["complaint_no"], "VOICE+SMS", msg_te, msg_en)
    return {"ok": True, "photo_url": photo_url, "message_te": msg_te, "message_en": msg_en}


@app.get("/api/escalations")
def list_escalations(view: str = "staff"):
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM escalations ORDER BY id DESC").fetchall()]
    conn.close()
    for r in rows:
        r["phone_masked"] = mask_phone(r["phone"])
        if view != "oversight":
            r.pop("phone", None)
            if r["is_anonymous"]:
                r["citizen_name"] = f"Protected Caller — {r['ward']}"
        else:
            r["phone_display"] = r["phone_masked"]
            r.pop("phone", None)
    return rows


@app.get("/api/notifications")
def list_notifications():
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 12").fetchall()]
    conn.close()
    return rows


@app.get("/api/scoreboard")
def get_scoreboard():
    """Live SLA Scoreboard: public view grouped by dept/wing (no individual shaming); oversight view by officer."""
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM complaints").fetchall()]
    conn.close()

    def aggregate(key_fn):
        buckets = {}
        for r in rows:
            k = key_fn(r)
            b = buckets.setdefault(k, {"name": k, "total": 0, "resolved": 0, "in_progress": 0, "on_time": 0, "photo_verified": 0, "overdue": 0})
            b["total"] += 1
            created = datetime.strptime(r["created_at"], "%Y-%m-%d %H:%M")
            sla = int(r.get("sla_days") or 5)
            if r["status"] == "resolved":
                b["resolved"] += 1
                if r.get("photo_url"):
                    b["photo_verified"] += 1
                if r.get("resolved_at"):
                    res_dt = datetime.strptime(r["resolved_at"], "%Y-%m-%d %H:%M")
                    if (res_dt - created).days <= sla:
                        b["on_time"] += 1
                else:
                    b["on_time"] += 1
            else:
                if r["status"] == "in_progress":
                    b["in_progress"] += 1
                if (datetime.now() - created).days > sla:
                    b["overdue"] += 1
        out = []
        for b in buckets.values():
            denom_res = max(1, b["resolved"])
            denom_tot = max(1, b["total"])
            b["resolution_rate_pct"] = round((b["resolved"] / denom_tot) * 100)
            b["on_time_pct"] = round((b["on_time"] / denom_res) * 100) if b["resolved"] else 0
            b["photo_proof_pct"] = round((b["photo_verified"] / denom_res) * 100) if b["resolved"] else 0
            out.append(b)
        out.sort(key=lambda x: (-x["resolution_rate_pct"], -x["on_time_pct"], x["overdue"]))
        return out

    return {
        "public_by_role": aggregate(lambda r: r.get("department_desk") or ROUTE_MAP.get(r["category"], ROUTE_MAP["general"])["desk"]),
        "oversight_by_officer": aggregate(lambda r: r.get("assigned_staff") or ROUTE_MAP.get(r["category"], ROUTE_MAP["general"]).get("staff", "M. Padma (Digital Assistant)")),
    }


@app.get("/api/stats")
def get_stats():
    conn = get_conn()
    s = dict(conn.execute("SELECT * FROM stats WHERE id = 1").fetchone())
    apps = conn.execute("SELECT submitted_on, sla_days, status FROM applications").fetchall()
    open_comp = conn.execute("SELECT COUNT(*) FROM complaints WHERE status = 'open'").fetchone()[0]
    esc_count = conn.execute("SELECT COUNT(*) FROM escalations").fetchone()[0]
    conn.close()
    overdue = sum(
        1 for a in apps
        if (datetime.now() - datetime.strptime(a["submitted_on"], "%Y-%m-%d %H:%M")).days > a["sla_days"]
        and a["status"] in ("pending", "rejected")
    )
    trips = s["trips_saved"]
    return {
        "trips_saved": trips,
        "wages_saved_inr": trips * 500,
        "overdue_files": overdue,
        "open_complaints": open_comp,
        "open_escalations": esc_count,
        "audio_deleted_count": s["audio_deleted_count"],
        "masked_views_count": s["masked_views_count"],
        "anonymous_count": s["anonymous_count"],
        "pii_blocked_count": s["pii_blocked_count"],
    }


app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))