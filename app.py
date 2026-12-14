"""Main Streamlit entrypoint for ULTRON - AI College Voice Assistant."""

from __future__ import annotations

import streamlit as st

import config
from components.dashboard import render_dashboard
from components.login import render_login_page
from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.excel_processor import bootstrap_initial_workbook_if_empty


def _load_custom_css() -> None:
    css_path = config.ASSETS_DIR / "style.css"
    if css_path.exists():
        css = css_path.read_text(encoding="utf-8")
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


@st.cache_resource
def _get_services() -> tuple[DatabaseManager, AuthManager]:
    db = DatabaseManager(config.DB_PATH)
    auth = AuthManager(db)
    bootstrap_initial_workbook_if_empty(db, config.DEFAULT_WORKBOOK_PATH)
    auth.ensure_bootstrap_admin_from_env()
    return db, auth


def main() -> None:
    st.set_page_config(
        page_title=f"{config.APP_NAME} — {config.APP_SUBTITLE}",
        page_icon="⚡",
        layout="wide",
        initial_sidebar_state="auto",
    )
    _load_custom_css()

    db, auth = _get_services()

    if config.PUBLIC_DIRECT_ACCESS:
        role = st.session_state.get("ultron_public_role", "staff")
        student_id = st.session_state.get("ultron_public_student_id")
        user_context = auth.get_public_context(role=role, student_id=student_id)
        if "ultron_chat_session_id" not in st.session_state:
            st.session_state["ultron_chat_session_id"] = f"public-{role}"
        render_dashboard(db=db, auth=auth, user_context=user_context)
        return

    session_token = st.session_state.get("ultron_session_token")
    user_context = auth.validate_session(session_token)

    if not user_context:
        if session_token:
            st.session_state.pop("ultron_session_token", None)
        render_login_page(auth)
    else:
        render_dashboard(db=db, auth=auth, user_context=user_context)


if __name__ == "__main__":
    main()
