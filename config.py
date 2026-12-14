"""Central configuration for ULTRON AI College Voice Assistant."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _get_env_or_secret(key: str, default: str = "") -> str:
    """Read setting from OS/.env environment first, falling back to Streamlit secrets if present."""
    env_val = os.getenv(key)
    if env_val is not None and env_val.strip() != "":
        return env_val.strip()
    try:
        import streamlit as st

        if key in st.secrets:
            val = st.secrets[key]
            if val is not None:
                return str(val).strip()
    except Exception:
        pass
    return default


def _resolve_path(raw_value: str, default_relative: str) -> Path:
    candidate = Path(raw_value.strip() if raw_value else default_relative)
    if candidate.is_absolute():
        return candidate
    return (BASE_DIR / candidate).resolve()


def _load_or_create_secret_key(data_dir: Path) -> str:
    env_secret = _get_env_or_secret("ULTRON_SECRET_KEY", "")
    if env_secret:
        return env_secret
    data_dir.mkdir(parents=True, exist_ok=True)
    key_file = data_dir / ".secret_key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_hex(32)
    key_file.write_text(generated, encoding="utf-8")
    return generated


APP_NAME: str = _get_env_or_secret("ULTRON_APP_NAME", "ULTRON") or "ULTRON"
APP_SUBTITLE: str = "COLLEGE INTELLIGENCE SYSTEM"
DEFAULT_COURSE_NAME: str = _get_env_or_secret("ULTRON_DEFAULT_COURSE_NAME", "Generative AI") or "Generative AI"
PUBLIC_DIRECT_ACCESS: bool = (
    _get_env_or_secret("ULTRON_PUBLIC_DIRECT_ACCESS", "true").lower() in {"1", "true", "yes"}
)

DATA_DIR: Path = BASE_DIR / "data"
STORAGE_DIR_RAW: str = _get_env_or_secret("ULTRON_STORAGE_DIR", "")
STORAGE_DIR: Path = _resolve_path(STORAGE_DIR_RAW, "data") if STORAGE_DIR_RAW else DATA_DIR
BACKUPS_DIR: Path = STORAGE_DIR / "backups"
EXPORTS_DIR: Path = STORAGE_DIR / "exports"
ASSETS_DIR: Path = BASE_DIR / "assets"

DB_PATH_RAW: str = _get_env_or_secret("ULTRON_DB_PATH", "")
DB_PATH: Path = _resolve_path(DB_PATH_RAW, "data/ultron.db") if DB_PATH_RAW else (STORAGE_DIR / "ultron.db")
DEFAULT_WORKBOOK_PATH: Path = _resolve_path(
    _get_env_or_secret("ULTRON_DEFAULT_WORKBOOK", ""),
    "data/IDM coimbatore_AIDS-A.xlsx",
)

# Gemini API configuration (never hardcode API keys)
GEMINI_API_KEY: str = _get_env_or_secret("GEMINI_API_KEY", "")
GEMINI_TEXT_MODEL: str = _get_env_or_secret("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite")
GEMINI_TTS_MODEL: str = _get_env_or_secret("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
GEMINI_STT_MODEL: str = _get_env_or_secret("GEMINI_STT_MODEL", "gemini-3.5-transcribe")
GEMINI_TTS_VOICE: str = _get_env_or_secret("GEMINI_TTS_VOICE", "Kore")

# Security & Session configuration
SECRET_KEY: str = _load_or_create_secret_key(STORAGE_DIR)
SESSION_TTL_MINUTES: int = int(_get_env_or_secret("ULTRON_SESSION_TTL_MINUTES", "480"))
OTP_TTL_MINUTES: int = int(_get_env_or_secret("ULTRON_OTP_TTL_MINUTES", "15"))
INVITE_TTL_HOURS: int = int(_get_env_or_secret("ULTRON_INVITE_TTL_HOURS", "72"))
MAX_LOGIN_ATTEMPTS: int = int(_get_env_or_secret("ULTRON_MAX_LOGIN_ATTEMPTS", "5"))
LOCKOUT_MINUTES: int = int(_get_env_or_secret("ULTRON_LOCKOUT_MINUTES", "15"))

# Initial Admin Bootstrap configuration
ADMIN_BOOTSTRAP_EMAIL: str = _get_env_or_secret("ULTRON_ADMIN_EMAIL", "").lower()
ADMIN_BOOTSTRAP_NAME: str = _get_env_or_secret("ULTRON_ADMIN_NAME", "System Administrator")
ADMIN_BOOTSTRAP_PASSWORD: str = _get_env_or_secret("ULTRON_ADMIN_PASSWORD", "")

# Optional SMTP configuration
SMTP_HOST: str = _get_env_or_secret("SMTP_HOST", "")
SMTP_PORT: int = int(_get_env_or_secret("SMTP_PORT", "587"))
SMTP_USER: str = _get_env_or_secret("SMTP_USER", "")
SMTP_PASSWORD: str = _get_env_or_secret("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL: str = _get_env_or_secret("SMTP_FROM_EMAIL", SMTP_USER)
SMTP_USE_TLS: bool = _get_env_or_secret("SMTP_USE_TLS", "true").lower() in {"1", "true", "yes"}

# Canonical student schema columns & mapping definitions
CANONICAL_COLUMNS: list[str] = [
    "name",
    "reg_no",
    "college_email",
    "start_date",
    "end_date",
    "department",
    "college",
]

DISPLAY_COLUMN_LABELS: dict[str, str] = {
    "name": "Name",
    "reg_no": "Reg no",
    "college_email": "College G-mail id",
    "start_date": "start date",
    "end_date": "End date",
    "department": "Department",
    "college": "College",
    "course_name": "Course",
}

COLUMN_ALIASES: dict[str, list[str]] = {
    "name": ["name", "student name", "full name", "student_name", "candidate name"],
    "reg_no": [
        "reg no",
        "reg_no",
        "regno",
        "register number",
        "register no",
        "registration number",
        "registration no",
        "roll no",
    ],
    "college_email": [
        "college g-mail id",
        "college gmail id",
        "college email",
        "college_email",
        "college mail id",
        "g-mail id",
        "gmail id",
        "email",
        "email id",
    ],
    "start_date": ["start date", "start_date", "starting date", "from date"],
    "end_date": ["end date", "end_date", "ending date", "to date"],
    "department": ["department", "dept", "branch", "programme"],
    "college": ["college", "college name", "institution", "institute"],
    "course_name": ["course", "course name", "course_name", "subject", "training course"],
}

ROLES: tuple[str, ...] = ("student", "staff", "admin")

STAFF_PERMISSION_DEFAULTS: dict[str, bool] = {
    "can_view_records": True,
    "can_search_students": True,
    "can_view_stats": True,
    "can_view_emails": True,
    "can_export_reports": True,
    "can_use_voice": True,
}

STAFF_PERMISSION_DESCRIPTIONS: dict[str, str] = {
    "can_view_records": "View authorized student records and student directory",
    "can_search_students": "Search students by register number or name",
    "can_view_stats": "View dataset counts, department statistics, and college info",
    "can_view_emails": "View student college email addresses in records and exports",
    "can_export_reports": "Export authorized student reports (CSV / Excel)",
    "can_use_voice": "Use ULTRON AI voice & text chatbot",
}
