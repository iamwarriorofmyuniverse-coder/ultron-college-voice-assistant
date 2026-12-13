"""Login, initial admin setup, student OTP/invite verification, and password reset UI."""

from __future__ import annotations

import streamlit as st

from database.auth_manager import AuthManager


def render_login_page(auth: AuthManager) -> None:
    """Render the ULTRON futuristic login and account activation interface."""
    st.markdown(
        """
        <div class="ultron-core-wrapper" style="max-width: 560px; margin: 0.6rem auto 1.2rem auto; padding: 1.4rem;">
            <div class="ultron-orb-stage idle">
                <div class="ultron-ring-outer"></div>
                <div class="ultron-ring-mid"></div>
                <div class="ultron-orb-core"></div>
            </div>
            <h1 class="ultron-brand" style="margin-top: 0.85rem; text-align: center;">ULTRON</h1>
            <div class="ultron-subtitle" style="text-align: center;">COLLEGE INTELLIGENCE SYSTEM</div>
            <div class="ultron-status-pill">SECURE ROLE-BASED ACCESS • ARGON2ID PROTECTED</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_left, col_center, col_right = st.columns([1, 2.2, 1])
    with col_center:
        if not auth.has_any_admin():
            st.warning(
                "No administrator account exists yet. Complete first-time Administrator provisioning to initialize ULTRON."
            )
            with st.form("initial_admin_setup_form"):
                admin_name = st.text_input("Administrator Name", value="System Administrator")
                admin_email = st.text_input("Administrator Email", placeholder="admin@cietcbe.edu.in")
                admin_pw = st.text_input("Strong Password", type="password")
                admin_pw2 = st.text_input("Confirm Password", type="password")
                submitted = st.form_submit_button("Initialize Administrator Account", width="stretch")
                if submitted:
                    if admin_pw != admin_pw2:
                        st.error("Passwords do not match.")
                    else:
                        try:
                            auth.create_initial_admin(
                                email=admin_email,
                                full_name=admin_name,
                                password=admin_pw,
                            )
                            st.success("Administrator account created! You can now sign in.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))
            return

        tab_login, tab_activate, tab_reset = st.tabs(
            ["Login", "Activate / Verify Account", "Password Reset"]
        )

        with tab_login:
            with st.form("ultron_login_form", clear_on_submit=False):
                email = st.text_input("Email", placeholder="name@cietcbe.edu.in")
                password = st.text_input("Password", type="password")
                submit_login = st.form_submit_button("Login", width="stretch")

            if submit_login:
                ok, message, ctx = auth.login(email, password)
                if ok and ctx:
                    st.session_state["ultron_session_token"] = ctx["session_token"]
                    st.session_state["ultron_chat_session_id"] = f"chat-{ctx['user']['id']}"
                    st.success("Authenticated. Launching ULTRON...")
                    st.rerun()
                else:
                    st.error(message)

        with tab_activate:
            st.caption(
                "Students must verify their college email using an Administrator-issued invitation code or OTP before setting a personal password. Register numbers are never accepted as passwords."
            )
            role_choice = st.radio(
                "Account Type",
                ["Student Email Verification", "Staff Invitation Activation"],
                horizontal=True,
            )

            with st.form("account_activation_form"):
                act_email = st.text_input("College / Staff Email", placeholder="25bad001@cietcbe.edu.in")
                act_code = st.text_input("Invitation Code or 6-Digit OTP", placeholder="ULT-XXXX-XXXX or 123456")
                act_pw = st.text_input("Create Strong Password", type="password")
                act_pw2 = st.text_input("Confirm Password", type="password")
                submit_act = st.form_submit_button("Verify Email & Set Password", width="stretch")

            if submit_act:
                if act_pw != act_pw2:
                    st.error("Passwords do not match.")
                elif role_choice == "Student Email Verification":
                    ok, msg = auth.verify_student_activation(
                        college_email=act_email,
                        verification_code=act_code,
                        new_password=act_pw,
                    )
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)
                else:
                    ok, msg = auth.activate_staff_invite(
                        email=act_email,
                        invite_code=act_code,
                        new_password=act_pw,
                    )
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)

            if role_choice == "Student Email Verification":
                with st.expander("Need a fresh OTP via email (SMTP)?"):
                    smtp_email = st.text_input("Registered College Email", key="smtp_otp_email")
                    if st.button("Send Verification OTP", key="send_smtp_otp_btn"):
                        ok, msg = auth.request_student_otp_via_smtp(smtp_email)
                        if ok:
                            st.success(msg)
                        else:
                            st.info(msg)

        with tab_reset:
            st.caption("Reset your password using an OTP sent via configured SMTP or issued by your Administrator.")
            with st.form("request_reset_otp_form"):
                req_email = st.text_input("Account Email", key="reset_req_email")
                req_btn = st.form_submit_button("Request Password Reset OTP")
            if req_btn:
                try:
                    res = auth.initiate_password_reset(email=req_email)
                    if res["email_sent"]:
                        st.success("A 6-digit password reset OTP has been emailed to you.")
                    else:
                        st.info(
                            "SMTP email is not configured on this server. Ask your Administrator to generate/share your reset OTP from the Admin Panel."
                        )
                except ValueError:
                    # Generic message to prevent account enumeration
                    st.info("If an active account matches that email, reset instructions have been processed.")

            with st.form("complete_reset_form"):
                res_email = st.text_input("Email", key="reset_comp_email")
                res_otp = st.text_input("6-Digit Reset OTP", key="reset_comp_otp")
                res_pw = st.text_input("New Password", type="password", key="reset_comp_pw")
                res_pw2 = st.text_input("Confirm New Password", type="password", key="reset_comp_pw2")
                comp_btn = st.form_submit_button("Complete Password Reset", width="stretch")

            if comp_btn:
                if res_pw != res_pw2:
                    st.error("Passwords do not match.")
                else:
                    ok, msg = auth.complete_password_reset(
                        email=res_email,
                        otp_code=res_otp,
                        new_password=res_pw,
                    )
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)
