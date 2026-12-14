"""Student Dashboard UI component — strictly scoped to the authenticated student's own record."""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.ai_engine import AIEngine
from modules.speech_to_text import SpeechToTextEngine
from modules.text_to_speech import TextToSpeechEngine
from components.chatbot import render_chatbot_interface


def render_student_panel(
    *,
    db: DatabaseManager,
    auth: AuthManager,
    user_context: dict[str, Any],
    ai_engine: AIEngine,
    stt_engine: SpeechToTextEngine,
    tts_engine: TextToSpeechEngine,
) -> None:
    """Render the Student dashboard with personal profile, security, and ULTRON assistant."""
    user = user_context["user"]
    profile = user_context.get("student_profile")

    if not profile:
        st.error("No verified student record is linked to your account. Please contact your Administrator.")
        return

    course_name = profile.get("course_name") or "Generative AI"
    st.markdown(
        f"""
        <div class="ultron-hero">
            <span class="role-badge">STUDENT PORTAL</span>
            <h2 style="margin: 0.45rem 0 0.2rem 0; color: #f8fafc;">
                Welcome, {html.escape(profile['name'])}
            </h2>
            <p style="margin: 0; color: #94a3b8; font-size: 0.92rem;">
                Register No: <strong style="color:#00e5ff;">{html.escape(profile['reg_no'])}</strong>
                &nbsp;|&nbsp; Department: <strong>{html.escape(profile['department'])}</strong>
                &nbsp;|&nbsp; Course: <strong style="color:#7dd3fc;">{html.escape(course_name)}</strong>
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    public_mode = bool(user_context.get("public_mode"))
    tab_titles = ["🎙️ ULTRON Voice & Chat Assistant", "🪪 My Student Profile"]
    if not public_mode:
        tab_titles.append("🔐 Account Security")
    tabs = st.tabs(tab_titles)
    tab_chat, tab_profile = tabs[0], tabs[1]
    tab_security = tabs[2] if not public_mode else None

    with tab_chat:
        render_chatbot_interface(
            db=db,
            user_context=user_context,
            ai_engine=ai_engine,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
        )

    with tab_profile:
        st.markdown("### Verified Personal Academic Record")
        st.caption("Privacy Protection: You can only view your own verified record.")

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Register Number</div>
                    <div class="ultron-kpi-value" style="font-size:1.15rem;">{html.escape(profile['reg_no'])}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with c2:
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Department</div>
                    <div class="ultron-kpi-value" style="font-size:1.05rem;">{html.escape(profile['department'])}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with c3:
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Course</div>
                    <div class="ultron-kpi-value" style="font-size:1.05rem;">{html.escape(course_name)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with c4:
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Recorded Period</div>
                    <div class="ultron-kpi-value" style="font-size:0.95rem;">{html.escape(profile['start_date'])} → {html.escape(profile['end_date'])}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">Official Details</div>
                <p><strong>Full Name:</strong> {html.escape(profile['name'])}</p>
                <p><strong>Register Number:</strong> <code>{html.escape(profile['reg_no'])}</code></p>
                <p><strong>College G-mail ID:</strong> {html.escape(profile['college_email'])}</p>
                <p><strong>Department:</strong> {html.escape(profile['department'])}</p>
                <p><strong>Course:</strong> {html.escape(course_name)}</p>
                <p><strong>College:</strong> {html.escape(profile['college'])}</p>
                <p><strong>Start Date:</strong> {html.escape(profile['start_date'])} &nbsp;|&nbsp; <strong>End Date:</strong> {html.escape(profile['end_date'])}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        extras = profile.get("extra_attributes") or {}
        if extras:
            st.markdown("#### Additional Recorded Fields")
            st.json(extras)

    if tab_security is not None:
        with tab_security:
            st.markdown("### Update Account Password")
            with st.form("student_change_password_form", clear_on_submit=True):
                cur_pw = st.text_input("Current Password", type="password")
                new_pw = st.text_input("New Strong Password", type="password")
                new_pw2 = st.text_input("Confirm New Password", type="password")
                btn = st.form_submit_button("Update Password")
            if btn:
                if new_pw != new_pw2:
                    st.error("New passwords do not match.")
                else:
                    ok, msg = auth.change_password(
                        user_id=int(user["id"]),
                        current_password=cur_pw,
                        new_password=new_pw,
                    )
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)
