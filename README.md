# ULTRON — AI College Voice Assistant

ULTRON is a secure, role-based AI College Voice Assistant built with **Python**, **Streamlit**, **SQLite**, **Pandas**, **OpenPyXL**, **Plotly**, **Argon2id**, and the **Google Gemini API** (`google-genai`).

## Features

- **Actual Dataset Integration**: Reads `data/IDM coimbatore_AIDS-A.xlsx` (`Sheet1`, 40 students in `B.tech AI and DS` at `Coimbatore Institute of Engineering and Technology`, recorded period `2026-07-12` to `2026-12-12`, Course: `Generative AI`).
- **Role-Based Access Control (RBAC)**:
  - **Student**: Strictly isolated to their own verified record (`Name`, `Reg no`, `College G-mail id`, `start date`, `End date`, `Department`, `College`, `Course`).
  - **Staff**: Configurable permissions assigned by Administrators (`can_view_records`, `can_search_students`, `can_view_stats`, `can_view_emails`, `can_export_reports`, `can_use_voice`, and `allowed_departments`).
  - **Administrator**: Full student management, Excel upload/mapping/diff-preview/import with backups, student/staff provisioning, permission assignment, data quality reports, and audit logs.
- **Security First**:
  - Argon2id password hashing (plus bcrypt verification compatibility).
  - Register numbers are **never** accepted as passwords or proof of identity.
  - Students must verify their college email via Administrator-issued invitation code or 6-digit OTP before activating access.
  - Gemini outputs structured query intents only — **never** arbitrary SQL and **never** authorizes requests.
- **Voice & Text Assistant**:
  - Push-to-Talk default voice input (`st.audio_input`) transcribed via `gemini-3.5-transcribe` (with `SpeechRecognition` fallback).
  - Optional browser wake-phrase (`Hey ULTRON`) dictation panel with truthful microphone status indicators.
  - Spoken audio replies synthesized via `gemini-3.8-flash-tts` (with `gTTS` & browser `speechSynthesis` fallback).

## Project Structure

```text
ULTRON/
├── app.py
├── config.py
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
├── assets/
│   └── style.css
├── components/
│   ├── admin_panel.py
│   ├── chatbot.py
│   ├── dashboard.py
│   ├── login.py
│   ├── staff_panel.py
│   └── student_panel.py
├── database/
│   ├── auth_manager.py
│   ├── db_manager.py
│   └── schema.py
├── modules/
│   ├── ai_engine.py
│   ├── analytics.py
│   ├── excel_processor.py
│   ├── permission_engine.py
│   ├── query_engine.py
│   ├── security.py
│   ├── speech_to_text.py
│   └── text_to_speech.py
├── data/
│   ├── .gitkeep
│   └── IDM coimbatore_AIDS-A.xlsx
└── tests/
    ├── test_auth.py
    ├── test_excel.py
    ├── test_permissions.py
    └── test_queries.py
```

## Setup & Installation

1. **Create and activate a Python 3.11+ virtual environment**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Configure environment variables (`.env`)**:
   Copy `.env.example` to `.env` and set your `GEMINI_API_KEY` (from Google AI Studio) and initial Administrator credentials (`ULTRON_ADMIN_EMAIL`, `ULTRON_ADMIN_PASSWORD`):
   ```env
   GEMINI_API_KEY=your_actual_gemini_api_key
   ULTRON_DEFAULT_COURSE_NAME=Generative AI
   ULTRON_ADMIN_EMAIL=admin@cietcbe.edu.in
   ULTRON_ADMIN_PASSWORD=ChangeMe!StrongAdminPass2026
   ```
   > Never commit `.env` or hardcode API keys in source files.

3. **Run the application**:
   ```powershell
   .\.venv\Scripts\streamlit.exe run app.py
   ```

4. **Run the automated test suite**:
   ```powershell
   .\.venv\Scripts\pytest.exe -v
   ```

## Production Deployment

A public `https://` URL is required for browser microphone recording (`st.audio_input` / Web Speech API) outside `localhost`.

### Option A: Render (Persistent SQLite Disk via `render.yaml`)
1. Push this repository to GitHub (`.gitignore` excludes `.env`, `.venv/`, `data/*.db`, and `data/backups/`).
2. In Render, click **New + → Blueprint** and select your repository.
3. Render reads [render.yaml](render.yaml), builds [Dockerfile](Dockerfile), mounts a persistent disk at `/var/data` (`ULTRON_STORAGE_DIR=/var/data`), and asks for your secret env vars:
   - `GEMINI_API_KEY`
   - `ULTRON_ADMIN_EMAIL`
   - `ULTRON_ADMIN_PASSWORD`
4. Render provisions an `https://ultron-college-assistant.onrender.com` production link.

### Option B: Docker / Google Cloud Run
```bash
docker build -t ultron-assistant .
docker run -p 8501:8501 -v ultron_data:/var/data -e ULTRON_STORAGE_DIR=/var/data --env-file .env ultron-assistant
```

