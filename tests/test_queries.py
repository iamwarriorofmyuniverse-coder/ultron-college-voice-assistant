"""End-to-end tests for ULTRON question answering, follow-ups, privacy, unavailable fields, and TTS/STT."""

from __future__ import annotations

from pathlib import Path

import config
from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.ai_engine import AIEngine
from modules.excel_processor import bootstrap_initial_workbook_if_empty
from modules.speech_to_text import SpeechToTextEngine
from modules.text_to_speech import TextToSpeechEngine


def _setup_query_env(tmp_path: Path):
    db = DatabaseManager(tmp_path / "query_test.db")
    bootstrap_initial_workbook_if_empty(db, config.DEFAULT_WORKBOOK_PATH)
    auth = AuthManager(db)
    admin = auth.create_initial_admin(
        email="admin@cietcbe.edu.in",
        full_name="Admin User",
        password="CietVault#2026!",
    )

    s1 = db.get_student_by_reg_no("71052508001")
    assert s1 is not None
    inv = auth.provision_student_invitation(
        student_id=s1["id"],
        admin_user_id=admin["id"],
        mode="otp",
    )
    auth.verify_student_activation(
        college_email=s1["college_email"],
        verification_code=inv["verification_code"],
        new_password="StudentOne#2026",
    )
    _, _, student_ctx = auth.login(s1["college_email"], "StudentOne#2026")

    auth.create_staff_account(
        email="staff@cietcbe.edu.in",
        full_name="Staff User",
        password="FacultyKey#2026!",
        created_by=admin["id"],
    )
    _, _, staff_ctx = auth.login("staff@cietcbe.edu.in", "FacultyKey#2026!")
    _, _, admin_ctx = auth.login("admin@cietcbe.edu.in", "CietVault#2026!")

    # Test with deterministic mode first for fast, predictable assertions
    ai = AIEngine(db, enable_gemini=False)
    return db, ai, student_ctx, staff_ctx, admin_ctx


def test_student_questions_followups_and_privacy(tmp_path: Path) -> None:
    _, ai, student_ctx, _, _ = _setup_query_env(tmp_path)
    sid = "sess-stu-1"

    r_reg = ai.handle_question(
        question="Hey Ultron, what is my register number?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert r_reg["authorized"] is True
    assert r_reg["wake_detected"] is True
    assert "71052508001" in r_reg["answer"]

    r_dept = ai.handle_question(
        question="What is my department?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert "B.tech AI and DS" in r_dept["answer"]

    r_email = ai.handle_question(
        question="What is my college email?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert "25bad001@cietcbe.edu.in" in r_email["answer"]

    r_start = ai.handle_question(
        question="When does my recorded period start?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert "2026-07-12" in r_start["answer"]

    # Follow-up question: "When does it end?"
    r_end = ai.handle_question(
        question="When does it end?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert "2026-12-12" in r_end["answer"]

    r_course = ai.handle_question(
        question="What is my course?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert "Generative AI" in r_course["answer"]

    r_prof = ai.handle_question(
        question="Show my profile.",
        user_context=student_ctx,
        session_id=sid,
    )
    assert "Abishek A S" in r_prof["answer"]
    assert "Coimbatore Institute of Engineering and Technology" in r_prof["answer"]

    # Unauthorized cross-student access MUST be blocked
    r_unauth = ai.handle_question(
        question="Find student 71052508004",
        user_context=student_ctx,
        session_id=sid,
    )
    assert r_unauth["authorized"] is False
    assert "71052508004" not in r_unauth["answer"]
    assert "25bad004" not in r_unauth["answer"]

    # Unavailable / fabricated fields MUST be refused without hallucination
    r_cgpa = ai.handle_question(
        question="What is my CGPA and attendance?",
        user_context=student_ctx,
        session_id=sid,
    )
    assert r_cgpa["intent"] == "OUT_OF_SCOPE_OR_UNAVAILABLE"
    assert "not recorded" in r_cgpa["answer"].lower()


def test_staff_and_admin_questions_and_followups(tmp_path: Path) -> None:
    _, ai, _, staff_ctx, admin_ctx = _setup_query_env(tmp_path)
    staff_sid = "sess-staff-1"
    admin_sid = "sess-admin-1"

    r_cnt = ai.handle_question(
        question="Hey Ultron, how many students are in this dataset?",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert r_cnt["authorized"] is True
    assert "40" in r_cnt["answer"]

    # Follow-up: "Show their department."
    r_dept_follow = ai.handle_question(
        question="Show their department.",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert r_dept_follow["authorized"] is True
    assert "B.tech AI and DS" in r_dept_follow["answer"]
    assert "only one department" in r_dept_follow["answer"].lower()

    r_aids = ai.handle_question(
        question="How many students belong to AIDS?",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert "40" in r_aids["answer"]

    r_names = ai.handle_question(
        question="Show all student names.",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert len(r_names["data"]["names"]) == 40

    r_search_reg = ai.handle_question(
        question="Find a student using register number 71052508017",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert "Deepika A" in r_search_reg["answer"]

    # Short register suffix (e.g. 'Reg no 22' -> 71052508022 Dharshan C)
    r_search_short = ai.handle_question(
        question="What is the name for Reg no 22?",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert r_search_short["authorized"] is True
    assert "Dharshan C" in r_search_short["answer"]
    assert "71052508022" in r_search_short["answer"]

    # Course name as staff
    r_course_staff = ai.handle_question(
        question="What is the course name?",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert r_course_staff["authorized"] is True
    assert "Generative AI" in r_course_staff["answer"]

    r_search_name = ai.handle_question(
        question="Search for a student by name Deepika",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert r_search_name["data"]["count"] == 2

    r_unique = ai.handle_question(
        question="How many unique register numbers are available?",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert "40" in r_unique["answer"]

    # Staff cannot view latest import info
    r_staff_import = ai.handle_question(
        question="Show the latest Excel import information.",
        user_context=staff_ctx,
        session_id=staff_sid,
    )
    assert r_staff_import["authorized"] is False

    # Admin can view duplicates, missing values, latest import, and export
    r_dups = ai.handle_question(
        question="How many duplicate records exist?",
        user_context=admin_ctx,
        session_id=admin_sid,
    )
    assert r_dups["data"]["db_duplicates"] == 0

    r_miss = ai.handle_question(
        question="Are there missing values?",
        user_context=admin_ctx,
        session_id=admin_sid,
    )
    assert r_miss["data"]["db_missing_cells"] == 0

    r_imp = ai.handle_question(
        question="Show the latest Excel import information.",
        user_context=admin_ctx,
        session_id=admin_sid,
    )
    assert r_imp["authorized"] is True
    assert "IDM coimbatore_AIDS-A.xlsx" in r_imp["answer"]

    r_exp = ai.handle_question(
        question="Export the student report.",
        user_context=admin_ctx,
        session_id=admin_sid,
    )
    assert r_exp["data"]["export_ready"] is True
    assert r_exp["data"]["record_count"] == 40


def test_live_gemini_nlu_and_voice_pipeline(tmp_path: Path) -> None:
    if not config.GEMINI_API_KEY:
        return
    db, _, _, staff_ctx, _ = _setup_query_env(tmp_path)
    ai_live = AIEngine(db, enable_gemini=True)

    res = ai_live.handle_question(
        question="Hey Ultron, how many students are in this dataset?",
        user_context=staff_ctx,
        session_id="sess-live-gemini",
    )
    assert res["authorized"] is True
    assert "40" in res["answer"]

    res_course = ai_live.handle_question(
        question="What is the course name?",
        user_context=staff_ctx,
        session_id="sess-live-gemini",
    )
    assert res_course["authorized"] is True
    assert "Generative AI" in res_course["answer"]

    res_reg22 = ai_live.handle_question(
        question="What is the name for Reg no 22?",
        user_context=staff_ctx,
        session_id="sess-live-gemini",
    )
    assert res_reg22["authorized"] is True
    assert "Dharshan C" in res_reg22["answer"]

    tts = TextToSpeechEngine()
    audio_bytes, mime, tts_eng = tts.synthesize_speech("There are 40 student records in B.tech AI and DS.")
    assert audio_bytes is not None and len(audio_bytes) > 1000
    assert "gemini" in tts_eng or tts_eng == "gtts"

    stt = SpeechToTextEngine()
    ok_stt, transcript, _ = stt.transcribe_audio_bytes(audio_bytes, mime_type=mime)
    assert ok_stt is True
    assert "40" in transcript or "forty" in transcript.lower()
