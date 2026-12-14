"""Staff Dashboard UI component — enforces Administrator-configured staff permissions."""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

from components.chatbot import render_chatbot_interface
from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.ai_engine import AIEngine
from modules.analytics import (
    build_college_chart,
    build_date_distribution_chart,
    build_department_chart,
    compute_dataset_analytics,
)
from modules.excel_processor import (
    export_students_csv_bytes,
    export_students_excel_bytes,
    students_to_export_dataframe,
)
from modules.speech_to_text import SpeechToTextEngine
from modules.text_to_speech import TextToSpeechEngine


def render_staff_panel(
    *,
    db: DatabaseManager,
    auth: AuthManager,
    user_context: dict[str, Any],
    ai_engine: AIEngine,
    stt_engine: SpeechToTextEngine,
    tts_engine: TextToSpeechEngine,
) -> None:
    """Render the Staff dashboard honoring configured access permissions."""
    user = user_context["user"]
    perms = user_context.get("staff_permissions") or {}
    allowed_depts = perms.get("allowed_departments") or []
    can_view_records = bool(perms.get("can_view_records", False))
    can_search = bool(perms.get("can_search_students", False))
    can_view_stats = bool(perms.get("can_view_stats", False))
    can_view_emails = bool(perms.get("can_view_emails", False))
    can_export = bool(perms.get("can_export_reports", False))

    analytics = compute_dataset_analytics(
        db,
        allowed_departments=allowed_depts or None,
        include_emails=can_view_emails,
    )

    dept_scope_label = ", ".join(allowed_depts) if allowed_depts else "All Authorized Departments"
    st.markdown(
        f"""
        <div class="ultron-hero">
            <span class="role-badge">STAFF PORTAL</span>
            <h2 style="margin: 0.45rem 0 0.2rem 0; color: #f8fafc;">
                Staff Console — {html.escape(user['full_name'])}
            </h2>
            <p style="margin: 0; color: #94a3b8; font-size: 0.90rem;">
                Department Scope: <strong style="color:#00e5ff;">{html.escape(dept_scope_label)}</strong>
                &nbsp;|&nbsp; Active Course: <strong style="color:#7dd3fc;">{html.escape(db.get_setting('active_course_name', 'Generative AI') or 'Generative AI')}</strong>
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if can_view_stats:
        k1, k2, k3, k4 = st.columns(4)
        with k1:
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Total Student Records</div>
                    <div class="ultron-kpi-value">{analytics['total_students']}</div>
                    <div class="ultron-kpi-sub">Active authorized records</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with k2:
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Unique Register Nos</div>
                    <div class="ultron-kpi-value">{analytics['unique_reg_no_count']}</div>
                    <div class="ultron-kpi-sub">Verified unique IDs</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with k3:
            dept_name = (
                analytics["department_distribution"][0]["Department"]
                if analytics["department_distribution"]
                else "N/A"
            )
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">Department</div>
                    <div class="ultron-kpi-value" style="font-size:1.05rem;">{html.escape(dept_name)}</div>
                    <div class="ultron-kpi-sub">{'Single department dataset' if analytics['single_department_only'] else f"{len(analytics['department_distribution'])} departments"}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with k4:
            college_name = (
                analytics["college_distribution"][0]["College"]
                if analytics["college_distribution"]
                else "N/A"
            )
            st.markdown(
                f"""
                <div class="ultron-card">
                    <div class="ultron-kpi-label">College</div>
                    <div class="ultron-kpi-value" style="font-size:0.90rem;">{html.escape(college_name)}</div>
                    <div class="ultron-kpi-sub">Course: Generative AI</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        st.info(f"{analytics['department_notice']} {analytics['scope_notice']}")

    public_mode = bool(user_context.get("public_mode"))
    tab_titles = ["🎙️ ULTRON Assistant", "🔍 Student Directory & Search", "📊 Department & Analytics"]
    if not public_mode:
        tab_titles.append("🔐 Account")
    tabs = st.tabs(tab_titles)
    tab_chat, tab_directory, tab_analytics = tabs[0], tabs[1], tabs[2]
    tab_account = tabs[3] if not public_mode else None

    with tab_chat:
        render_chatbot_interface(
            db=db,
            user_context=user_context,
            ai_engine=ai_engine,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
        )

    with tab_directory:
        if not (can_view_records or can_search):
            st.warning("Your staff account does not currently have permission to view or search student records.")
        else:
            c_search, c_mode = st.columns([3, 1])
            with c_search:
                search_query = st.text_input(
                    "Search Students",
                    placeholder="Search by Register Number (e.g. 71052508001) or Name (e.g. Deepika)...",
                    disabled=not can_search,
                )
            with c_mode:
                st.markdown("<div style='padding-top:1.7rem;'></div>", unsafe_allow_html=True)
                st.caption(f"Email visibility: {'Visible' if can_view_emails else 'Restricted'}")

            if search_query.strip() and can_search:
                students = db.list_students(
                    include_inactive=False,
                    allowed_departments=allowed_depts or None,
                    search=search_query.strip(),
                )
            elif can_view_records:
                students = db.list_students(
                    include_inactive=False,
                    allowed_departments=allowed_depts or None,
                )
            else:
                students = []
                st.info("Enter a Register Number or Name to search (full directory listing is disabled for your account).")

            if students:
                df_students = students_to_export_dataframe(students, include_emails=can_view_emails)
                st.dataframe(df_students, width="stretch", hide_index=True)

                if can_export:
                    dl1, dl2 = st.columns(2)
                    with dl1:
                        st.download_button(
                            "⬇️ Export Authorized CSV",
                            data=export_students_csv_bytes(students, include_emails=can_view_emails),
                            file_name="ultron_staff_authorized_students.csv",
                            mime="text/csv",
                            width="stretch",
                        )
                    with dl2:
                        st.download_button(
                            "⬇️ Export Authorized Excel (.xlsx)",
                            data=export_students_excel_bytes(students, include_emails=can_view_emails),
                            file_name="ultron_staff_authorized_students.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            width="stretch",
                        )
                else:
                    st.caption("Report export is disabled for your staff permissions.")
            elif search_query.strip():
                st.warning("No matching student records found within your authorized scope.")

    with tab_analytics:
        if not can_view_stats:
            st.warning("Analytics access is disabled for your staff permissions.")
        else:
            c_left, c_right = st.columns(2)
            with c_left:
                st.plotly_chart(build_department_chart(analytics), width="stretch")
            with c_right:
                st.plotly_chart(build_college_chart(analytics), width="stretch")
            st.plotly_chart(build_date_distribution_chart(analytics), width="stretch")

    if tab_account is not None:
        with tab_account:
            st.markdown("### My Staff Permissions & Password")
            st.json(perms)
            with st.form("staff_change_password_form", clear_on_submit=True):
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
