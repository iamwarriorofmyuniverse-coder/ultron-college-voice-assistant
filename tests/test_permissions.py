"""Tests for strict RBAC, student privacy isolation, and configurable staff permissions."""

from __future__ import annotations

from pathlib import Path

import config
from database.auth_manager import AuthManager
from database.db_manager import DatabaseManager
from modules.excel_processor import bootstrap_initial_workbook_if_empty
from modules.permission_engine import PermissionEngine


def _build_contexts(tmp_path: Path):
    db = DatabaseManager(tmp_path / "perm_test.db")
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

    return db, auth, PermissionEngine(db), student_ctx, staff_ctx, admin_ctx


def test_student_cannot_access_other_students_or_admin_data(tmp_path: Path) -> None:
    db, _, perm, student_ctx, _, _ = _build_contexts(tmp_path)

    # Own profile & own reg no allowed
    assert perm.authorize_intent(user_context=student_ctx, intent="GET_OWN_PROFILE").allowed is True
    assert perm.authorize_intent(
        user_context=student_ctx,
        intent="SEARCH_STUDENT_BY_REG_NO",
        target_reg_no="71052508001",
    ).allowed is True

    # Another student's reg no denied
    other_reg = perm.authorize_intent(
        user_context=student_ctx,
        intent="SEARCH_STUDENT_BY_REG_NO",
        target_reg_no="71052508004",
    )
    assert other_reg.allowed is False

    # Another student's name denied
    other_name = perm.authorize_intent(
        user_context=student_ctx,
        intent="SEARCH_STUDENT_BY_NAME",
        target_name="Agilesh",
    )
    assert other_name.allowed is False

    # Listing all records, names, counts, or imports denied
    for restricted_intent in (
        "LIST_STUDENT_NAMES",
        "LIST_STUDENT_RECORDS",
        "GET_TOTAL_COUNT",
        "GET_LATEST_IMPORT_INFO",
        "ADMIN_EXPORT_REPORT",
    ):
        assert perm.authorize_intent(user_context=student_ctx, intent=restricted_intent).allowed is False

    # Non-schema attributes rejected
    bad_field = perm.authorize_intent(
        user_context=student_ctx,
        intent="GET_OWN_FIELD",
        requested_fields=["cgpa"],
    )
    assert bad_field.allowed is False

    # Denials logged in audit_logs
    denials = db.get_audit_logs(status_filter="denied")
    assert len(denials) >= 5


def test_staff_configurable_permissions_and_admin_exclusivity(tmp_path: Path) -> None:
    _, auth, perm, _, staff_ctx, admin_ctx = _build_contexts(tmp_path)
    staff_id = staff_ctx["user"]["id"]

    # Default staff permissions allow stats, search, records, voice; deny admin-only import info
    assert perm.authorize_intent(user_context=staff_ctx, intent="GET_TOTAL_COUNT").allowed is True
    assert perm.authorize_intent(user_context=staff_ctx, intent="GET_LATEST_IMPORT_INFO").allowed is False

    # Disable search, email visibility, and voice for staff
    updated_perms = auth.update_staff_permissions(
        staff_user_id=staff_id,
        permissions={
            "can_view_records": True,
            "can_search_students": False,
            "can_view_stats": True,
            "can_view_emails": False,
            "can_export_reports": False,
            "can_use_voice": False,
        },
        admin_user_id=admin_ctx["user"]["id"],
    )
    staff_ctx["staff_permissions"] = updated_perms

    assert perm.authorize_intent(
        user_context=staff_ctx,
        intent="SEARCH_STUDENT_BY_REG_NO",
        target_reg_no="71052508001",
    ).allowed is False
    assert perm.authorize_intent(user_context=staff_ctx, intent="ADMIN_EXPORT_REPORT").allowed is False
    assert perm.authorize_intent(
        user_context=staff_ctx,
        intent="GET_TOTAL_COUNT",
        input_mode="voice",
    ).allowed is False

    rec_dec = perm.authorize_intent(user_context=staff_ctx, intent="LIST_STUDENT_RECORDS")
    assert rec_dec.allowed is True
    assert rec_dec.can_view_emails is False

    # Admin can do everything
    assert perm.authorize_intent(user_context=admin_ctx, intent="GET_LATEST_IMPORT_INFO").allowed is True
    assert perm.authorize_intent(user_context=admin_ctx, intent="LIST_STUDENT_RECORDS").allowed is True
