"""Tests for Excel detection, column mapping, validation, diff preview, backups, and exports."""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
import pytest

import config
from database.db_manager import DatabaseManager
from modules.excel_processor import (
    analyze_import_diff,
    auto_detect_column_mapping,
    bootstrap_initial_workbook_if_empty,
    create_workbook_backup,
    export_students_csv_bytes,
    export_students_excel_bytes,
    get_excel_sheet_names,
    read_excel_sheet,
    validate_and_transform_dataframe,
)


def _to_xlsx_bytes(df: pd.DataFrame, sheet_name: str = "Sheet1") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
    buf.seek(0)
    return buf.getvalue()


def test_actual_workbook_structure_and_bootstrap(tmp_path: Path) -> None:
    workbook = config.DEFAULT_WORKBOOK_PATH
    assert workbook.exists(), f"Expected workbook at {workbook}"

    sheets = get_excel_sheet_names(workbook)
    assert "Sheet1" in sheets

    df, selected = read_excel_sheet(workbook, "Sheet1")
    assert selected == "Sheet1"
    assert len(df) == 40
    assert list(df.columns) == [
        "Name",
        "Reg no",
        "College G-mail id",
        "start date",
        "End date",
        "Department",
        "College",
    ]

    mapping = auto_detect_column_mapping(list(df.columns))
    for canonical in config.CANONICAL_COLUMNS:
        assert mapping[canonical] is not None

    validation = validate_and_transform_dataframe(df, column_mapping=mapping)
    assert validation["valid"] is True
    assert len(validation["records"]) == 40
    assert validation["duplicate_reg_nos"] == []
    assert validation["missing_value_cells"] == 0
    assert all(r["course_name"] == "Generative AI" for r in validation["records"])

    db = DatabaseManager(tmp_path / "ultron_test.db")
    summary = bootstrap_initial_workbook_if_empty(db, workbook)
    assert summary is not None
    assert summary["new_count"] == 40
    assert len(db.list_students()) == 40


def test_duplicate_and_missing_value_detection() -> None:
    df = pd.DataFrame(
        [
            {
                "Name": "Student One",
                "Reg no": "71052508001",
                "College G-mail id": "25bad001@cietcbe.edu.in",
                "start date": "2026-07-12",
                "End date": "2026-12-12",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
            },
            {
                "Name": "Student One Dup",
                "Reg no": "71052508001",
                "College G-mail id": "25bad002@cietcbe.edu.in",
                "start date": "2026-07-12",
                "End date": "2026-12-12",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
            },
            {
                "Name": "Missing Email Student",
                "Reg no": "71052508099",
                "College G-mail id": "",
                "start date": "2026-07-12",
                "End date": "2026-12-12",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
            },
        ]
    )
    mapping = auto_detect_column_mapping(list(df.columns))
    res = validate_and_transform_dataframe(df, column_mapping=mapping)
    assert res["valid"] is False
    assert "71052508001" in res["duplicate_reg_nos"]
    assert res["missing_value_cells"] >= 1


def test_flexible_columns_diff_preview_backup_and_no_silent_delete(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "diff_test.db")
    initial_df = pd.DataFrame(
        [
            {
                "Name": "Abishek A S",
                "Reg no": "71052508001",
                "College G-mail id": "25bad001@cietcbe.edu.in",
                "start date": "2026-07-12",
                "End date": "2026-12-12",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
            },
            {
                "Name": "Agilesh R",
                "Reg no": "71052508004",
                "College G-mail id": "25bad004@cietcbe.edu.in",
                "start date": "2026-07-12",
                "End date": "2026-12-12",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
            },
        ]
    )
    m1 = auto_detect_column_mapping(list(initial_df.columns))
    v1 = validate_and_transform_dataframe(initial_df, column_mapping=m1)
    db.commit_import_records(
        records=v1["records"],
        filename="batch1.xlsx",
        sheet_name="Sheet1",
        backup_path=None,
        course_name="Generative AI",
        column_mapping={k: val for k, val in m1.items() if val},
        extra_columns=[],
        duplicate_count=0,
        missing_value_count=0,
        validation_errors=[],
        is_complete_college_dataset=False,
        imported_by=None,
    )

    # Updated workbook: 1 modified (with extra flexible column), 1 new, and 71052508004 omitted (must be retained!)
    updated_df = pd.DataFrame(
        [
            {
                "Name": "Abishek A S",
                "Reg no": "71052508001",
                "College G-mail id": "25bad001@cietcbe.edu.in",
                "start date": "2026-07-12",
                "End date": "2026-12-15",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
                "Batch": "AIDS-A",
            },
            {
                "Name": "New Student",
                "Reg no": "71052508099",
                "College G-mail id": "25bad099@cietcbe.edu.in",
                "start date": "2026-07-12",
                "End date": "2026-12-12",
                "Department": "B.tech AI and DS",
                "College": "Coimbatore Institute of Engineering and Technology",
                "Batch": "AIDS-A",
            },
        ]
    )
    raw_bytes = _to_xlsx_bytes(updated_df)
    df_read, _ = read_excel_sheet(raw_bytes)
    m2 = auto_detect_column_mapping(list(df_read.columns))
    v2 = validate_and_transform_dataframe(df_read, column_mapping=m2)
    assert v2["extra_columns"] == ["Batch"]

    diff = analyze_import_diff(db, v2["records"])
    assert diff["new_count"] == 1
    assert diff["modified_count"] == 1
    assert diff["unchanged_count"] == 0
    assert diff["retained_existing_count"] == 1

    backup = create_workbook_backup(
        source_bytes=raw_bytes,
        original_filename="updated.xlsx",
        backups_dir=tmp_path / "backups",
    )
    assert Path(backup).exists()

    commit = db.commit_import_records(
        records=v2["records"],
        filename="updated.xlsx",
        sheet_name="Sheet1",
        backup_path=backup,
        course_name="Generative AI",
        column_mapping={k: val for k, val in m2.items() if val},
        extra_columns=v2["extra_columns"],
        duplicate_count=0,
        missing_value_count=0,
        validation_errors=[],
        is_complete_college_dataset=False,
        imported_by=None,
    )
    assert commit["new_count"] == 1
    assert commit["updated_count"] == 1
    # Existing student 71052508004 must still exist (never deleted silently)
    all_students = db.list_students(include_inactive=True)
    assert len(all_students) == 3
    abishek = db.get_student_by_reg_no("71052508001")
    assert abishek is not None
    assert abishek["end_date"] == "2026-12-15"
    assert abishek["extra_attributes"] == {"Batch": "AIDS-A"}

    # Exports
    csv_bytes = export_students_csv_bytes(all_students, include_emails=False)
    assert b"[Restricted]" in csv_bytes
    xlsx_bytes = export_students_excel_bytes(all_students, include_emails=True)
    assert len(xlsx_bytes) > 100
