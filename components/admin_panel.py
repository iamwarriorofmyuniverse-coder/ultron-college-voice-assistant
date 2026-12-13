"""Administrator Dashboard UI component — complete management, Excel import, provisioning, and analytics."""

from __future__ import annotations

import html
from typing import Any

import pandas as pd
import streamlit as st

import config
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
    analyze_import_diff,
    auto_detect_column_mapping,
    create_workbook_backup,
    export_students_csv_bytes,
    export_students_excel_bytes,
    get_excel_sheet_names,
    read_excel_sheet,
    students_to_export_dataframe,
    validate_and_transform_dataframe,
)
from modules.speech_to_text import SpeechToTextEngine
from modules.text_to_speech import TextToSpeechEngine


def render_admin_panel(
    *,
    db: DatabaseManager,
    auth: AuthManager,
    user_context: dict[str, Any],
    ai_engine: AIEngine,
    stt_engine: SpeechToTextEngine,
    tts_engine: TextToSpeechEngine,
) -> None:
    """Render the full ULTRON Administrator Control Center."""
    user = user_context["user"]
    admin_id = int(user["id"])
    admin_email = user["email"]

    analytics = compute_dataset_analytics(db, include_emails=True)
    latest_import = analytics["latest_import"]

    st.markdown(
        f"""
        <div class="ultron-hero">
            <span class="role-badge">ADMINISTRATOR CONTROL CENTER</span>
            <h2 style="margin: 0.45rem 0 0.2rem 0; color: #f8fafc;">
                Welcome, {html.escape(user['full_name'])}
            </h2>
            <p style="margin: 0; color: #94a3b8; font-size: 0.90rem;">
                Active Course: <strong style="color:#00e5ff;">{html.escape(db.get_setting('active_course_name', config.DEFAULT_COURSE_NAME) or config.DEFAULT_COURSE_NAME)}</strong>
                &nbsp;|&nbsp; Latest Import: <strong>{html.escape(latest_import['filename'] if latest_import else 'None')}</strong>
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Top KPI row
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">Total Student Records</div>
                <div class="ultron-kpi-value">{analytics['total_students']}</div>
                <div class="ultron-kpi-sub">Unique Reg Nos: {analytics['unique_reg_no_count']}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k2:
        dept_label = (
            analytics["department_distribution"][0]["Department"]
            if analytics["department_distribution"]
            else "N/A"
        )
        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">Departments</div>
                <div class="ultron-kpi-value" style="font-size:1.05rem;">{html.escape(dept_label)}</div>
                <div class="ultron-kpi-sub">{'Single department only' if analytics['single_department_only'] else f"{len(analytics['department_distribution'])} departments"}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k3:
        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">Data Quality</div>
                <div class="ultron-kpi-value" style="font-size:1.15rem;">
                    {len(analytics['duplicate_reg_nos_in_db'])} Dupes / {analytics['total_missing_cells_in_db']} Missing
                </div>
                <div class="ultron-kpi-sub">Active database integrity</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k4:
        user_count = len(auth.list_users())
        verified_students = sum(
            1 for u in auth.list_users(role="student") if u.get("email_verified")
        )
        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">Accounts</div>
                <div class="ultron-kpi-value">{user_count}</div>
                <div class="ultron-kpi-sub">Verified students: {verified_students}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    tabs = st.tabs(
        [
            "📊 Analytics & Quality",
            "🎙️ ULTRON Assistant",
            "📥 Excel Upload & Sync",
            "🎓 Students & Accounts",
            "🛡️ Staff & Permissions",
            "🧾 History, Logs & Exports",
        ]
    )

    with tabs[0]:
        _render_admin_analytics_tab(db, analytics)

    with tabs[1]:
        render_chatbot_interface(
            db=db,
            user_context=user_context,
            ai_engine=ai_engine,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
        )

    with tabs[2]:
        _render_excel_upload_tab(db, admin_id=admin_id, admin_email=admin_email)

    with tabs[3]:
        _render_student_management_tab(db, auth, admin_id=admin_id, admin_email=admin_email)

    with tabs[4]:
        _render_staff_management_tab(db, auth, admin_id=admin_id, admin_email=admin_email)

    with tabs[5]:
        _render_history_logs_exports_tab(db, analytics)


# ----------------------------------------------------------------------
# Tab 1: Analytics & Data Quality
# ----------------------------------------------------------------------
def _render_admin_analytics_tab(db: DatabaseManager, analytics: dict[str, Any]) -> None:
    st.markdown("### Dataset Analytics & Completeness Governance")
    st.info(f"{analytics['department_notice']} {analytics['scope_notice']}")

    confirmed_now = analytics["dataset_complete_confirmed"]
    new_confirmed = st.checkbox(
        "Administrator Confirmation: Confirm that the current imported records represent the entire college",
        value=confirmed_now,
        key="admin_confirm_complete_college_cb",
    )
    if new_confirmed != confirmed_now:
        db.set_setting("dataset_complete_confirmed", "true" if new_confirmed else "false")
        db.log_event(
            action="DATASET_SCOPE_UPDATED",
            actor_role="admin",
            target="dataset_complete_confirmed",
            status="success",
            details=f"Set to {new_confirmed}",
        )
        st.rerun()

    c1, c2 = st.columns(2)
    with c1:
        st.plotly_chart(build_department_chart(analytics), width="stretch")
    with c2:
        st.plotly_chart(build_college_chart(analytics), width="stretch")

    st.plotly_chart(build_date_distribution_chart(analytics), width="stretch")

    st.markdown("### Data Quality & Missing Value Report")
    q1, q2 = st.columns(2)
    with q1:
        missing_df = pd.DataFrame(
            [
                {"Column": config.DISPLAY_COLUMN_LABELS.get(k, k), "Missing Count": v}
                for k, v in analytics["missing_by_field"].items()
            ]
        )
        st.dataframe(missing_df, width="stretch", hide_index=True)
    with q2:
        st.markdown(
            f"""
            <div class="ultron-card">
                <div class="ultron-kpi-label">Integrity Check Summary</div>
                <p><strong>Unique Register Numbers:</strong> {analytics['unique_reg_no_count']} / {analytics['total_students']}</p>
                <p><strong>Unique College Emails:</strong> {analytics['unique_email_count']} / {analytics['total_students']}</p>
                <p><strong>Duplicate Reg Nos (DB):</strong> {len(analytics['duplicate_reg_nos_in_db'])}</p>
                <p><strong>Missing Required Cells (DB):</strong> {analytics['total_missing_cells_in_db']}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )


# ----------------------------------------------------------------------
# Tab 2 (index 2): Excel Upload & Sync Wizard
# ----------------------------------------------------------------------
def _render_excel_upload_tab(db: DatabaseManager, *, admin_id: int, admin_email: str) -> None:
    st.markdown("### Excel Workbook Processor (Pandas + OpenPyXL)")
    st.caption(
        "Upload a new or updated `.xlsx` workbook. ULTRON previews sheets, auto-detects columns, validates register numbers/duplicates/missing cells, "
        "shows New vs Modified vs Unchanged records, backs up the prior dataset, and waits for your explicit confirmation before saving."
    )

    uploaded = st.file_uploader("Upload Student Workbook (.xlsx)", type=["xlsx"], key="admin_excel_uploader")
    if not uploaded:
        st.info("Upload an Excel `.xlsx` file above to begin inspection and import.")
        return

    file_bytes = uploaded.getvalue()
    try:
        sheets = get_excel_sheet_names(file_bytes)
    except Exception as exc:
        st.error(f"Could not read Excel workbook: {exc}")
        return

    c_sheet, c_course = st.columns(2)
    with c_sheet:
        selected_sheet = st.selectbox("Select Worksheet", options=sheets, index=0)
    with c_course:
        default_course = st.text_input(
            "Default Course Name (used if Excel has no Course column)",
            value=db.get_setting("active_course_name", config.DEFAULT_COURSE_NAME) or config.DEFAULT_COURSE_NAME,
        )

    df_raw, sheet_used = read_excel_sheet(file_bytes, selected_sheet)
    st.markdown(f"#### Worksheet Preview (`{sheet_used}` — {len(df_raw)} rows, {len(df_raw.columns)} columns)")
    st.dataframe(df_raw.head(15), width="stretch", hide_index=True)

    detected = auto_detect_column_mapping(list(df_raw.columns))
    st.markdown("#### Column Mapping (Auto-Detected — Override Manually if Needed)")
    col_options = ["<None>"] + list(df_raw.columns)

    manual_mapping: dict[str, str | None] = {}
    map_cols = st.columns(4)
    all_fields = config.CANONICAL_COLUMNS + ["course_name"]
    for idx, field_key in enumerate(all_fields):
        label = config.DISPLAY_COLUMN_LABELS.get(field_key, field_key)
        detected_col = detected.get(field_key)
        default_idx = col_options.index(detected_col) if detected_col in col_options else 0
        with map_cols[idx % 4]:
            chosen = st.selectbox(
                f"{label} {'*' if field_key in config.CANONICAL_COLUMNS else '(Optional)'}",
                options=col_options,
                index=default_idx,
                key=f"excel_map_{field_key}",
            )
            manual_mapping[field_key] = None if chosen == "<None>" else chosen

    validation = validate_and_transform_dataframe(
        df_raw,
        column_mapping=manual_mapping,
        default_course_name=default_course.strip() or config.DEFAULT_COURSE_NAME,
    )

    if validation["extra_columns"]:
        st.info(
            f"Additional flexible columns detected and preserved in `extra_attributes`: {', '.join(validation['extra_columns'])}"
        )

    st.markdown("#### Pre-Import Validation & Data Quality Summary")
    v1, v2, v3, v4 = st.columns(4)
    v1.metric("Importable Rows", len(validation["records"]))
    v2.metric("Duplicate Reg Nos", len(validation["duplicate_reg_nos"]))
    v3.metric("Missing Cells", validation["missing_value_cells"])
    v4.metric("Validation Warnings", len(validation["validation_errors"]))

    if validation["validation_errors"]:
        with st.expander("View Validation Errors / Warnings", expanded=True):
            for err in validation["validation_errors"][:50]:
                st.warning(err)

    if not validation["has_importable_records"]:
        st.error("No valid student records are ready to import. Fix the column mapping or worksheet data.")
        return

    diff = analyze_import_diff(db, validation["records"])
    st.markdown("#### Change Analysis vs Current SQLite Database")
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("New Students", diff["new_count"])
    d2.metric("Modified Records", diff["modified_count"])
    d3.metric("Unchanged Records", diff["unchanged_count"])
    d4.metric("Retained Existing Only in DB", diff["retained_existing_count"])

    if diff["new_records"]:
        with st.expander(f"Preview New Students ({diff['new_count']})", expanded=False):
            st.dataframe(pd.DataFrame(diff["new_records"]), width="stretch", hide_index=True)

    if diff["modified_records"]:
        with st.expander(f"Preview Modified Records ({diff['modified_count']})", expanded=True):
            st.json(diff["modified_records"])

    if diff["retained_only_in_db"]:
        st.caption(
            f"Note: {len(diff['retained_only_in_db'])} existing DB student(s) are not in this file and will be RETAINED (never deleted silently)."
        )

    is_complete_flag = st.checkbox(
        "Confirm this workbook represents the complete college dataset (leave unchecked if department/batch only)",
        value=db.is_dataset_complete_confirmed(),
        key="excel_import_complete_flag",
    )
    confirm_commit = st.checkbox(
        "I have reviewed the diff summary and confirm importing these records into SQLite (a backup will be created automatically).",
        value=False,
        key="excel_confirm_commit_cb",
    )
    notes = st.text_input("Import Notes (Optional)", placeholder="e.g., Updated Batch AIDS-A Fall 2026")

    if st.button("Confirm & Import Records", type="primary", disabled=not confirm_commit):
        backup_path = create_workbook_backup(
            source_bytes=file_bytes,
            original_filename=uploaded.name,
        )
        cleaned_mapping = {k: v for k, v in manual_mapping.items() if v}
        summary = db.commit_import_records(
            records=validation["records"],
            filename=uploaded.name,
            sheet_name=sheet_used,
            backup_path=backup_path,
            course_name=default_course.strip() or config.DEFAULT_COURSE_NAME,
            column_mapping=cleaned_mapping,
            extra_columns=validation["extra_columns"],
            duplicate_count=len(validation["duplicate_reg_nos"]),
            missing_value_count=validation["missing_value_cells"],
            validation_errors=validation["validation_errors"],
            is_complete_college_dataset=is_complete_flag,
            imported_by=admin_id,
            actor_email=admin_email,
            notes=notes,
        )
        st.success(
            f"Import #{summary['import_id']} complete! Added {summary['new_count']} new, "
            f"updated {summary['updated_count']}, unchanged {summary['unchanged_count']}. "
            f"Backup saved at `{summary['backup_path']}`."
        )
        st.rerun()


# ----------------------------------------------------------------------
# Tab 3 (index 3): Student Records & Account Provisioning
# ----------------------------------------------------------------------
def _render_student_management_tab(
    db: DatabaseManager,
    auth: AuthManager,
    *,
    admin_id: int,
    admin_email: str,
) -> None:
    st.markdown("### Student Records & Account Provisioning")

    sub_records, sub_provision = st.tabs(
        ["✏️ View & Update Student Records", "🔑 Student Account Provisioning & OTP"]
    )

    with sub_records:
        search = st.text_input("Filter Students", placeholder="Search by name, reg no, or email...", key="admin_stu_filter")
        students = db.list_students(include_inactive=True, search=search.strip() or None)
        if not students:
            st.info("No student records found.")
        else:
            st.dataframe(
                students_to_export_dataframe(students, include_emails=True),
                width="stretch",
                hide_index=True,
            )

            st.markdown("#### Update Individual Student Record")
            options = {f"{s['reg_no']} — {s['name']}": s for s in students}
            selected_label = st.selectbox("Select Student to Edit", options=list(options.keys()))
            selected_student = options[selected_label]

            with st.form("admin_edit_student_form"):
                c1, c2 = st.columns(2)
                with c1:
                    u_name = st.text_input("Name", value=selected_student["name"])
                    u_email = st.text_input("College G-mail id", value=selected_student["college_email"])
                    u_dept = st.text_input("Department", value=selected_student["department"])
                    u_course = st.text_input("Course", value=selected_student.get("course_name") or config.DEFAULT_COURSE_NAME)
                with c2:
                    u_college = st.text_input("College", value=selected_student["college"])
                    u_start = st.text_input("Start Date (YYYY-MM-DD)", value=selected_student["start_date"])
                    u_end = st.text_input("End Date (YYYY-MM-DD)", value=selected_student["end_date"])
                    u_active = st.checkbox("Active Record", value=bool(selected_student.get("is_active", 1)))
                save_stu = st.form_submit_button("Save Student Record Updates")

            if save_stu:
                try:
                    db.update_student_record(
                        selected_student["id"],
                        {
                            "name": u_name,
                            "college_email": u_email,
                            "department": u_dept,
                            "course_name": u_course,
                            "college": u_college,
                            "start_date": u_start,
                            "end_date": u_end,
                            "is_active": u_active,
                        },
                        actor_user_id=admin_id,
                        actor_email=admin_email,
                        actor_role="admin",
                    )
                    st.success(f"Updated record for {selected_student['reg_no']}.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Update failed: {exc}")

    with sub_provision:
        st.caption(
            "Students never log in using register numbers as passwords. Provision their account here to generate a one-time invitation code or 6-digit OTP; "
            "students must verify their college email and create a strong password before accessing ULTRON."
        )
        students = db.list_students(include_inactive=False)
        student_users = auth.list_users(role="student")
        user_by_stu_id = {u["student_id"]: u for u in student_users if u.get("student_id")}

        bc1, bc2 = st.columns(2)
        with bc1:
            if st.button("Provision Invites for All Unverified Students", width="stretch"):
                items = auth.provision_bulk_students(
                    admin_user_id=admin_id,
                    admin_email=admin_email,
                    only_unverified=True,
                )
                st.session_state["last_bulk_student_invites"] = items
                st.success(f"Provisioned {len(items)} unverified student account(s).")
        with bc2:
            if st.session_state.get("last_bulk_student_invites"):
                invites_df = pd.DataFrame(
                    [
                        {
                            "Reg No": i["reg_no"],
                            "Name": i["name"],
                            "College Email": i["email"],
                            "One-Time Invite Code": i["verification_code"],
                            "Expires At": i["expires_at"],
                        }
                        for i in st.session_state["last_bulk_student_invites"]
                    ]
                )
                st.download_button(
                    "⬇️ Download Provisioned One-Time Invite Codes (CSV)",
                    data=invites_df.to_csv(index=False).encode("utf-8"),
                    file_name="ultron_student_invites_onetime.csv",
                    mime="text/csv",
                    width="stretch",
                )

        if st.session_state.get("last_bulk_student_invites"):
            with st.expander("View Generated One-Time Invitation Codes (Shown Once)", expanded=True):
                st.dataframe(
                    pd.DataFrame(st.session_state["last_bulk_student_invites"])[
                        ["reg_no", "name", "email", "verification_code", "expires_at", "email_sent"]
                    ],
                    width="stretch",
                    hide_index=True,
                )

        st.markdown("#### Single Student Account Control")
        if students:
            stu_map = {f"{s['reg_no']} — {s['name']} ({s['college_email']})": s for s in students}
            sel_label = st.selectbox("Select Student", options=list(stu_map.keys()), key="prov_single_stu")
            sel_stu = stu_map[sel_label]
            linked_user = user_by_stu_id.get(sel_stu["id"])

            if linked_user:
                st.write(
                    f"**Account Status:** Active={bool(linked_user['is_active'])} | "
                    f"Email Verified={bool(linked_user['email_verified'])} | "
                    f"Last Login={linked_user.get('last_login_at') or 'Never'}"
                )
            else:
                st.write("**Account Status:** Not yet provisioned")

            a1, a2, a3, a4 = st.columns(4)
            with a1:
                if st.button("Issue Invite Code", key="single_inv_btn", width="stretch"):
                    res = auth.provision_student_invitation(
                        student_id=sel_stu["id"],
                        admin_user_id=admin_id,
                        admin_email=admin_email,
                        mode="invite",
                    )
                    st.success(f"One-Time Invite Code for {res['email']}: `{res['verification_code']}`")
            with a2:
                if st.button("Issue 6-Digit Email OTP", key="single_otp_btn", width="stretch"):
                    res = auth.provision_student_invitation(
                        student_id=sel_stu["id"],
                        admin_user_id=admin_id,
                        admin_email=admin_email,
                        mode="otp",
                    )
                    st.success(f"One-Time 6-Digit OTP for {res['email']}: `{res['verification_code']}`")
            with a3:
                if linked_user:
                    target_active = not bool(linked_user["is_active"])
                    btn_label = "Activate Account" if target_active else "Deactivate Account"
                    if st.button(btn_label, key="toggle_stu_active_btn", width="stretch"):
                        auth.set_user_active_status(
                            target_user_id=linked_user["id"],
                            is_active=target_active,
                            admin_user_id=admin_id,
                            actor_email=admin_email,
                        )
                        st.rerun()
            with a4:
                if linked_user and linked_user["is_active"]:
                    if st.button("Issue Reset OTP", key="stu_reset_otp_btn", width="stretch"):
                        res = auth.initiate_password_reset(
                            email=linked_user["email"],
                            admin_user_id=admin_id,
                            actor_email=admin_email,
                        )
                        st.success(f"Reset OTP for {res['email']}: `{res['otp']}`")


# ----------------------------------------------------------------------
# Tab 4 (index 4): Staff Account & Permission Management
# ----------------------------------------------------------------------
def _render_staff_management_tab(
    db: DatabaseManager,
    auth: AuthManager,
    *,
    admin_id: int,
    admin_email: str,
) -> None:
    st.markdown("### Staff Accounts & Granular Permissions")

    all_depts = sorted({s["department"] for s in db.list_students(include_inactive=False) if s.get("department")})

    with st.expander("➕ Create New Staff Account", expanded=True):
        with st.form("admin_create_staff_form", clear_on_submit=True):
            c1, c2 = st.columns(2)
            with c1:
                st_name = st.text_input("Staff Full Name", placeholder="Dr. Priya Nair")
                st_email = st.text_input("Staff Email", placeholder="staff@cietcbe.edu.in")
                st_mode = st.radio(
                    "Provisioning Mode",
                    ["Set Initial Password Directly", "Generate One-Time Invitation Code"],
                    horizontal=True,
                )
                st_pw = st.text_input("Initial Strong Password (if setting directly)", type="password")
            with c2:
                st.markdown("**Assign Permissions:**")
                p_view = st.checkbox("View Student Records", value=True, key="new_p_view")
                p_search = st.checkbox("Search Students", value=True, key="new_p_search")
                p_stats = st.checkbox("View Department & Dataset Statistics", value=True, key="new_p_stats")
                p_emails = st.checkbox("View College Email Addresses", value=True, key="new_p_emails")
                p_export = st.checkbox("Export Authorized Reports", value=True, key="new_p_export")
                p_voice = st.checkbox("Use ULTRON Voice Assistant", value=True, key="new_p_voice")
                p_depts = st.multiselect(
                    "Restrict to Departments (leave empty for all)",
                    options=all_depts,
                    key="new_p_depts",
                )
            submit_staff = st.form_submit_button("Create Staff Account")

        if submit_staff:
            try:
                use_invite = st_mode == "Generate One-Time Invitation Code"
                created = auth.create_staff_account(
                    email=st_email,
                    full_name=st_name,
                    password=None if use_invite else st_pw,
                    permissions={
                        "can_view_records": p_view,
                        "can_search_students": p_search,
                        "can_view_stats": p_stats,
                        "can_view_emails": p_emails,
                        "can_export_reports": p_export,
                        "can_use_voice": p_voice,
                    },
                    allowed_departments=p_depts,
                    use_invite=use_invite,
                    created_by=admin_id,
                    actor_email=admin_email,
                )
                if created.get("invite_code"):
                    st.success(
                        f"Staff account created for {created['user']['email']}. One-Time Invitation Code: `{created['invite_code']}`"
                    )
                else:
                    st.success(f"Staff account created for {created['user']['email']} and ready for login.")
            except ValueError as exc:
                st.error(str(exc))

    st.markdown("#### Manage Existing Staff Accounts")
    staff_users = auth.list_users(role="staff")
    if not staff_users:
        st.info("No staff accounts exist yet. Create one above.")
        return

    staff_map = {f"{u['full_name']} ({u['email']})": u for u in staff_users}
    selected_staff_label = st.selectbox("Select Staff Member", options=list(staff_map.keys()))
    staff_user = staff_map[selected_staff_label]
    staff_id = int(staff_user["id"])
    cur_perms = auth.get_staff_permissions(staff_id)

    st.write(
        f"**Active:** {bool(staff_user['is_active'])} | "
        f"**Verified:** {bool(staff_user['email_verified'])} | "
        f"**Last Login:** {staff_user.get('last_login_at') or 'Never'}"
    )

    with st.form(f"edit_staff_perms_{staff_id}"):
        pc1, pc2 = st.columns(2)
        with pc1:
            ep_view = st.checkbox("View Student Records", value=cur_perms["can_view_records"])
            ep_search = st.checkbox("Search Students", value=cur_perms["can_search_students"])
            ep_stats = st.checkbox("View Statistics", value=cur_perms["can_view_stats"])
        with pc2:
            ep_emails = st.checkbox("View College Emails", value=cur_perms["can_view_emails"])
            ep_export = st.checkbox("Export Reports", value=cur_perms["can_export_reports"])
            ep_voice = st.checkbox("Use Voice Assistant", value=cur_perms["can_use_voice"])

        ep_depts = st.multiselect(
            "Allowed Departments (empty = all)",
            options=all_depts,
            default=[d for d in cur_perms.get("allowed_departments", []) if d in all_depts],
        )
        save_perms = st.form_submit_button("Save Staff Permissions")

    if save_perms:
        auth.update_staff_permissions(
            staff_user_id=staff_id,
            permissions={
                "can_view_records": ep_view,
                "can_search_students": ep_search,
                "can_view_stats": ep_stats,
                "can_view_emails": ep_emails,
                "can_export_reports": ep_export,
                "can_use_voice": ep_voice,
            },
            allowed_departments=ep_depts,
            admin_user_id=admin_id,
            actor_email=admin_email,
        )
        st.success("Staff permissions updated.")
        st.rerun()

    b1, b2 = st.columns(2)
    with b1:
        next_active = not bool(staff_user["is_active"])
        if st.button(
            "Activate Staff Account" if next_active else "Deactivate Staff Account",
            key=f"toggle_staff_{staff_id}",
            width="stretch",
        ):
            auth.set_user_active_status(
                target_user_id=staff_id,
                is_active=next_active,
                admin_user_id=admin_id,
                actor_email=admin_email,
            )
            st.rerun()
    with b2:
        if staff_user["is_active"] and st.button(
            "Generate Staff Password Reset OTP",
            key=f"reset_staff_{staff_id}",
            width="stretch",
        ):
            res = auth.initiate_password_reset(
                email=staff_user["email"],
                admin_user_id=admin_id,
                actor_email=admin_email,
            )
            st.success(f"Password Reset OTP for {res['email']}: `{res['otp']}`")


# ----------------------------------------------------------------------
# Tab 5 (index 5): Import History, System Logs & Report Export
# ----------------------------------------------------------------------
def _render_history_logs_exports_tab(db: DatabaseManager, analytics: dict[str, Any]) -> None:
    st.markdown("### Export Full Student Dataset Reports")
    students = analytics["students"]
    if students:
        c1, c2 = st.columns(2)
        with c1:
            st.download_button(
                "⬇️ Download Complete Dataset (CSV)",
                data=export_students_csv_bytes(students, include_emails=True),
                file_name="ultron_complete_student_report.csv",
                mime="text/csv",
                width="stretch",
            )
        with c2:
            st.download_button(
                "⬇️ Download Complete Dataset (Excel .xlsx)",
                data=export_students_excel_bytes(students, include_emails=True),
                file_name="ultron_complete_student_report.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )

    st.markdown("### Excel Import History & Backups")
    history = db.get_import_history(limit=50)
    if history:
        hist_df = pd.DataFrame(
            [
                {
                    "ID": h["id"],
                    "Filename": h["filename"],
                    "Sheet": h["sheet_name"],
                    "Course": h["course_name"],
                    "Total Rows": h["total_rows"],
                    "New": h["new_count"],
                    "Updated": h["updated_count"],
                    "Unchanged": h["unchanged_count"],
                    "Duplicates": h["duplicate_count"],
                    "Missing Cells": h["missing_value_count"],
                    "Backup Path": h.get("backup_path") or "",
                    "Imported By": h.get("imported_by_email") or "system",
                    "Imported At": h["imported_at"],
                }
                for h in history
            ]
        )
        st.dataframe(hist_df, width="stretch", hide_index=True)
    else:
        st.info("No Excel imports logged yet.")

    st.markdown("### Security & System Audit Logs")
    f1, f2 = st.columns(2)
    with f1:
        status_filter = st.selectbox("Filter Status", options=["All", "success", "denied", "error"])
    with f2:
        limit_val = st.slider("Log Limit", min_value=20, max_value=200, value=60, step=20)
    logs = db.get_audit_logs(
        limit=limit_val,
        status_filter=None if status_filter == "All" else status_filter,
    )
    if logs:
        st.dataframe(pd.DataFrame(logs), width="stretch", hide_index=True)
    else:
        st.info("No audit logs matching filter.")
