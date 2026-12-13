"""Tests for Argon2 authentication, student email verification, password rules, lockout, and sessions."""

from __future__ import annotations

from pathlib import Path

import config
from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.excel_processor import bootstrap_initial_workbook_if_empty


def _setup_env(tmp_path: Path) -> tuple[DatabaseManager, AuthManager, dict]:
    db = DatabaseManager(tmp_path / "auth_test.db")
    bootstrap_initial_workbook_if_empty(db, config.DEFAULT_WORKBOOK_PATH)
    auth = AuthManager(db)
    admin = auth.create_initial_admin(
        email="admin@cietcbe.edu.in",
        full_name="Test Admin",
        password="CietVault#2026!",
    )
    return db, auth, admin


def test_student_verification_and_reg_no_password_rejection(tmp_path: Path) -> None:
    db, auth, admin = _setup_env(tmp_path)
    student = db.get_student_by_reg_no("71052508001")
    assert student is not None

    prov = auth.provision_student_invitation(
        student_id=student["id"],
        admin_user_id=admin["id"],
        admin_email=admin["email"],
        mode="invite",
    )
    code = prov["verification_code"]

    # Login before verification must fail
    ok, _, _ = auth.login(student["college_email"], "StudentStrong#2026")
    assert ok is False

    # Register number cannot be used as password
    ok_reg, msg_reg = auth.verify_student_activation(
        college_email=student["college_email"],
        verification_code=code,
        new_password=student["reg_no"],
    )
    assert ok_reg is False
    assert "register number" in msg_reg.lower() or "numeric" in msg_reg.lower()

    # Invalid code fails
    ok_bad, _ = auth.verify_student_activation(
        college_email=student["college_email"],
        verification_code="ULT-WRONG-CODE",
        new_password="StudentStrong#2026",
    )
    assert ok_bad is False

    # Valid code activates account
    ok_good, _ = auth.verify_student_activation(
        college_email=student["college_email"],
        verification_code=code,
        new_password="StudentStrong#2026",
    )
    assert ok_good is True

    # Login succeeds & Argon2 hash used
    ok_login, _, ctx = auth.login(student["college_email"], "StudentStrong#2026")
    assert ok_login is True
    assert ctx is not None
    assert ctx["user"]["role"] == "student"
    assert ctx["student_profile"]["reg_no"] == "71052508001"

    with db.get_connection() as conn:
        pw_hash = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?",
            (ctx["user"]["id"],),
        ).fetchone()["password_hash"]
    assert pw_hash.startswith("$argon2")

    # Logout revokes session
    auth.logout(ctx["session_token"])
    assert auth.validate_session(ctx["session_token"]) is None


def test_staff_invite_deactivation_lockout_and_password_reset(tmp_path: Path) -> None:
    db, auth, admin = _setup_env(tmp_path)

    staff_res = auth.create_staff_account(
        email="staff.ai@cietcbe.edu.in",
        full_name="Prof. AI",
        use_invite=True,
        created_by=admin["id"],
        actor_email=admin["email"],
    )
    invite = staff_res["invite_code"]
    assert invite is not None

    ok_act, _ = auth.activate_staff_invite(
        email="staff.ai@cietcbe.edu.in",
        invite_code=invite,
        new_password="StaffStrong#2026",
    )
    assert ok_act is True

    ok_login, _, ctx = auth.login("staff.ai@cietcbe.edu.in", "StaffStrong#2026")
    assert ok_login is True and ctx is not None

    # Deactivating account immediately revokes active session
    auth.set_user_active_status(
        target_user_id=ctx["user"]["id"],
        is_active=False,
        admin_user_id=admin["id"],
        actor_email=admin["email"],
    )
    assert auth.validate_session(ctx["session_token"]) is None

    # Reactivate and test password reset
    auth.set_user_active_status(
        target_user_id=ctx["user"]["id"],
        is_active=True,
        admin_user_id=admin["id"],
        actor_email=admin["email"],
    )
    reset_info = auth.initiate_password_reset(
        email="staff.ai@cietcbe.edu.in",
        admin_user_id=admin["id"],
        actor_email=admin["email"],
    )
    ok_res, _ = auth.complete_password_reset(
        email="staff.ai@cietcbe.edu.in",
        otp_code=reset_info["otp"],
        new_password="StaffUpdated#2026",
    )
    assert ok_res is True

    # Repeated bad logins lock the account
    for _ in range(config.MAX_LOGIN_ATTEMPTS):
        ok_bad, _, _ = auth.login("staff.ai@cietcbe.edu.in", "WrongPass#123")
        assert ok_bad is False
    ok_locked, lock_msg, _ = auth.login("staff.ai@cietcbe.edu.in", "StaffUpdated#2026")
    assert ok_locked is False
    assert "locked" in lock_msg.lower()
