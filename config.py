"""Central configuration for ULTRON AI College Voice Assistant."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _resolve_path(raw_value: str, default_relative: str) -> Path:
    candidate = Path(raw_value.strip() if raw_value else default_relative)
    if candidate.is_absolute():
        return candidate
    return (BASE_DIR / candidate).resolve()


def _load_or_create_secret_key(data_dir: Path) -> str:
    env_secret = os.getenv("ULTRON_SECRET_KEY", "").strip()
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


APP_NAME: str = os.getenv("ULTRON_APP_NAME", "ULTRON").strip() or "ULTRON"
APP_SUBTITLE: str = "COLLEGE INTELLIGENCE SYSTEM"
DEFAULT_COURSE_NAME: str = os.getenv("ULTRON_DEFAULT_COURSE_NAME", "Generative AI").strip() or "Generative AI"

DATA_DIR: Path = BASE_DIR / "data"
STORAGE_DIR: Path = (
    _resolve_path(os.getenv("ULTRON_STORAGE_DIR", ""), "data")
    if os.getenv("ULTRON_STORAGE_DIR", "").strip()
    else DATA_DIR
)
BACKUPS_DIR: Path = STORAGE_DIR / "backups"
EXPORTS_DIR: Path = STORAGE_DIR / "exports"
ASSETS_DIR: Path = BASE_DIR / "assets"

DB_PATH: Path = (
    _resolve_path(os.getenv("ULTRON_DB_PATH", ""), "data/ultron.db")
    if os.getenv("ULTRON_DB_PATH", "").strip()
    else (STORAGE_DIR / "ultron.db")
)
DEFAULT_WORKBOOK_PATH: Path = _resolve_path(
    os.getenv("ULTRON_DEFAULT_WORKBOOK", ""),
    "data/IDM coimbatore_AIDS-A.xlsx",
)

# Gemini API configuration (never hardcode API keys)
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_TEXT_MODEL: str = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite").strip()
GEMINI_TTS_MODEL: str = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip()
GEMINI_STT_MODEL: str = os.getenv("GEMINI_STT_MODEL", "gemini-3.5-transcribe").strip()
GEMINI_TTS_VOICE: str = os.getenv("GEMINI_TTS_VOICE", "Kore").strip()

# Security & Session configuration
SECRET_KEY: str = _load_or_create_secret_key(STORAGE_DIR)
SESSION_TTL_MINUTES: int = int(os.getenv("ULTRON_SESSION_TTL_MINUTES", "480"))
OTP_TTL_MINUTES: int = int(os.getenv("ULTRON_OTP_TTL_MINUTES", "15"))
INVITE_TTL_HOURS: int = int(os.getenv("ULTRON_INVITE_TTL_HOURS", "72"))
MAX_LOGIN_ATTEMPTS: int = int(os.getenv("ULTRON_MAX_LOGIN_ATTEMPTS", "5"))
LOCKOUT_MINUTES: int = int(os.getenv("ULTRON_LOCKOUT_MINUTES", "15"))

# Initial Admin Bootstrap configuration
ADMIN_BOOTSTRAP_EMAIL: str = os.getenv("ULTRON_ADMIN_EMAIL", "").strip().lower()
ADMIN_BOOTSTRAP_NAME: str = os.getenv("ULTRON_ADMIN_NAME", "System Administrator").strip()
ADMIN_BOOTSTRAP_PASSWORD: str = os.getenv("ULTRON_ADMIN_PASSWORD", "")

# Optional SMTP configuration
SMTP_HOST: str = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER: str = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL: str = os.getenv("SMTP_FROM_EMAIL", SMTP_USER).strip()
SMTP_USE_TLS: bool = os.getenv("SMTP_USE_TLS", "true").strip().lower() in {"1", "true", "yes"}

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
