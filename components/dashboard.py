"""Role router, public mode switcher, and sidebar shell for ULTRON."""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

import config
from components.admin_panel import render_admin_panel
from components.staff_panel import render_staff_panel
from components.student_panel import render_student_panel
from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.ai_engine import AIEngine
from modules.speech_to_text import SpeechToTextEngine
from modules.text_to_speech import TextToSpeechEngine


def render_dashboard(
    *,
    db: DatabaseManager,
    auth: AuthManager,
    user_context: dict[str, Any],
) -> None:
    """Render the workspace switcher/sidebar and route to the active role dashboard."""
    user = user_context["user"]
    role = user["role"]
    public_mode = bool(user_context.get("public_mode"))

    ai_engine = AIEngine(db)
    stt_engine = SpeechToTextEngine()
    tts_engine = TextToSpeechEngine()

    if public_mode:
        role_labels = {
            "staff": "Staff Assistant (Dataset & Search)",
            "student": "Student Assistant (Personal Profile)",
            "admin": "Administrator (Excel & Management)",
        }
        label_to_role = {v: k for k, v in role_labels.items()}
        current_label = role_labels.get(role, role_labels["staff"])

        c_mode, c_stu = st.columns([2.2, 1.8])
        with c_mode:
            selected_label = st.radio(
                "Workspace Mode",
                options=list(role_labels.values()),
                index=list(role_labels.values()).index(current_label),
                horizontal=True,
                key="ultron_top_role_switch",
            )
            new_role = label_to_role[selected_label]
            if new_role != role:
                st.session_state["ultron_public_role"] = new_role
                st.session_state["ultron_chat_session_id"] = f"public-{new_role}"
                st.session_state.pop("ultron_latest_audio", None)
                st.session_state.pop("ultron_latest_table", None)
                st.rerun()

        with c_stu:
            if role == "student":
                students = db.list_students(include_inactive=False)
                if students:
                    stu_options = {f"{s['reg_no']} — {s['name']}": int(s["id"]) for s in students}
                    current_stu_id = (user_context.get("student_profile") or {}).get("id")
                    option_labels = list(stu_options.keys())
                    default_idx = next(
                        (i for i, k in enumerate(option_labels) if stu_options[k] == current_stu_id),
                        0,
                    )
                    chosen_stu_label = st.selectbox(
                        "Active Student",
                        options=option_labels,
                        index=default_idx,
                        key="ultron_public_student_picker",
                    )
                    chosen_stu_id = stu_options[chosen_stu_label]
                    if chosen_stu_id != current_stu_id:
                        st.session_state["ultron_public_student_id"] = chosen_stu_id
                        st.session_state["ultron_chat_session_id"] = f"public-student-{chosen_stu_id}"
                        st.session_state.pop("ultron_latest_audio", None)
                        st.session_state.pop("ultron_latest_table", None)
                        st.rerun()

    with st.sidebar:
        session_heading = "Public Direct Workspace" if public_mode else "Authenticated Session"
        st.markdown(
            f"""
            <div style="text-align:center; padding: 0.6rem 0 0.8rem 0;">
                <div class="ultron-brand" style="font-size:1.35rem;">ULTRON</div>
                <div class="ultron-subtitle" style="font-size:0.60rem;">COLLEGE INTELLIGENCE SYSTEM</div>
            </div>
            <div class="ultron-card">
                <div class="ultron-kpi-label">{session_heading}</div>
                <div style="font-weight:700; color:#f8fafc; margin-bottom:0.2rem;">
                    {html.escape(user['full_name'])}
                </div>
                <div style="font-size:0.82rem; color:#94a3b8; word-break:break-all;">
                    {html.escape(user['email'])}
                </div>
                <div style="margin-top:0.55rem;">
                    <span class="role-badge">{html.escape(role.upper())}</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">System Engine Status</div>
                <div style="font-size:0.82rem; color:#cbd5e1; line-height:1.55;">
                    <div>• AI Engine: <strong>{'Gemini Connected' if bool(config.GEMINI_API_KEY) else 'Deterministic Local Mode'}</strong></div>
                    <div>• Course: <strong>{html.escape(db.get_setting('active_course_name', config.DEFAULT_COURSE_NAME) or config.DEFAULT_COURSE_NAME)}</strong></div>
                    <div>• Database: <strong>SQLite Verified</strong></div>
                    <div>• Voice: <strong>Push-to-Talk + TTS</strong></div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if not public_mode:
            if st.button("🚪 Logout", width="stretch", key="ultron_logout_btn"):
                auth.logout(st.session_state.get("ultron_session_token"))
                for key in list(st.session_state.keys()):
                    if key.startswith("ultron_"):
                        st.session_state.pop(key, None)
                st.rerun()

    if role == "student":
        render_student_panel(
            db=db,
            auth=auth,
            user_context=user_context,
            ai_engine=ai_engine,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
        )
    elif role == "staff":
        render_staff_panel(
            db=db,
            auth=auth,
            user_context=user_context,
            ai_engine=ai_engine,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
        )
    elif role == "admin":
        render_admin_panel(
            db=db,
            auth=auth,
            user_context=user_context,
            ai_engine=ai_engine,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
        )
    else:
        st.error("Unknown role assigned to account. Contact administrator.")
