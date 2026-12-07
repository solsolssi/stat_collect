"""파이프라인 전체 흐름 시험. 실제 일괄등록 파일(4._정부조직.xlsx)과 일부러 틀린 파일을 쓴다.

실행: python -m pytest tests -q
"""

from __future__ import annotations

import csv
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpipe.pipeline import Pipeline  # noqa: E402
from statpipe.config import load_settings  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "4._정부조직.xlsx"

REGISTRY = """sheet_name,yearbook_code,title,unit,base_date,source,owner_email,growth_threshold,total_rule
그림4-1. 정부조직 변천,1-1-1-2,정부조직 변천,-,,,org@example.go.kr,,
시험 인원 현황,9-9-9-1,시험 인원 현황,명,,,test@example.go.kr,0.2,계=남+여
"""


@pytest.fixture()
def env(tmp_path: Path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "registry.csv").write_text(REGISTRY, encoding="utf-8")
    (tmp_path / "config" / "settings.toml").write_text(
        """
[paths]
inbox = "data/inbox"
runs = "data/runs"
archive = "data/archive"
registry = "config/registry.csv"
[database]
url = "sqlite:///data/statpipe.db"
[validation]
target_year = 2025
growth_threshold = 0.30
[mail]
enabled = false
admin = ["admin@example.go.kr"]
""",
        encoding="utf-8",
    )
    (tmp_path / "data" / "inbox").mkdir(parents=True)
    return tmp_path


def run(env: Path, run_id: str) -> tuple[Pipeline, dict]:
    pipeline = Pipeline(load_settings(env / "config" / "settings.toml"), run_id)
    return pipeline, pipeline.run_all()


def issues_of(pipeline: Pipeline) -> list[dict]:
    return json.loads((pipeline.run_dir / "validated.json").read_text(encoding="utf-8"))["issues"]


def db_rows(env: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(env / "data" / "statpipe.db") as conn:
        return conn.execute(sql).fetchall()


def make_sheet(path: Path, sheet: str, rows: list[list]) -> Path:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet
    for row in rows:
        worksheet.append(row)
    workbook.save(path)
    return path


def test_real_upload_file_end_to_end(env: Path):
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    pipeline, result = run(env, "run1")

    # ② 변환: 시트1형은 표로, 시트2형(연혁·설명문)은 건너뜀
    tables = json.loads((pipeline.run_dir / "validated.json").read_text(encoding="utf-8"))["tables"]
    kinds = {t["sheet_name"]: (t["kind"], t["status"]) for t in tables}
    assert kinds["그림4-1. 정부조직 변천"] == ("series", "확인 필요")
    assert kinds["정부조직 변천 내용"] == ("unsupported", "건너뜀")

    # ③ 검증: 처 4→6(+50%)만 증감률 경고, 오류 의심 없음
    issues = issues_of(pipeline)
    assert not [i for i in issues if i["severity"] == "오류 의심"]
    growth = [i for i in issues if i["rule_id"] == "R08"]
    assert [(i["column_name"], i["row_no"]) for i in growth] == [("처", 14)]
    assert "+50.0%" in growth[0]["message"]

    # ⑤ 적재: 13개 연도 × 4개 항목, 연보 표 1-1-1-2와 같은 값
    values = dict(((p, item), v) for p, item, v in db_rows(env, "SELECT period, item, value_text FROM observations WHERE yearbook_code='1-1-1-2'"))
    assert len(values) == 52
    assert [values[("2013", c)] for c in ["부", "처", "청", "위원회"]] == ["17", "3", "18", "6"]
    assert [values[("2025", c)] for c in ["부", "처", "청", "위원회"]] == ["19", "6", "18", "8"]
    assert db_rows(env, "SELECT status FROM submission_files") == [("일부 적재",)]
    assert result["load"]["file_results"][0]["status"] == "일부 적재"
    assert not (env / "data" / "inbox" / FIXTURE.name).exists()
    assert (env / "data" / "archive" / "run1" / "일부 적재" / FIXTURE.name).exists()

    # ④ 알림: 오류 목록 CSV(엑셀용 BOM)와 메일 파일(관리자 1통 + 담당자 1통)
    with (pipeline.run_dir / "오류목록.csv").open(encoding="utf-8-sig") as handle:
        header = next(csv.reader(handle))
    assert header[:3] == ["등급", "파일", "시트"]
    assert len(list((pipeline.run_dir / "outbox").glob("*.eml"))) == 2
    assert "1-1-1-2" in (pipeline.run_dir / "요약.txt").read_text(encoding="utf-8")

    # 담당자 메일: 그 통계의 결과와 고칠 항목만, 관리자용 실행 요약은 없음
    import email
    from email import policy
    mails = [email.message_from_bytes(p.read_bytes(), policy=policy.default)
             for p in sorted((pipeline.run_dir / "outbox").glob("*.eml"))]
    owner_mail = next(m for m in mails if m["To"] == "org@example.go.kr")
    body = owner_mail.get_body(("plain",)).get_content()
    assert owner_mail["Subject"] == "[통계수집·검수] 1-1-1-2 정부조직 변천 확인 요청 (확인 필요 1건)"
    assert "통계: 1-1-1-2 정부조직 변천" in body
    assert "14행 처: 전년 대비 +50.0%" in body
    assert "run1" not in body and "이번 처리 파일" not in body and "정부조직 변천 내용" not in body
    assert [p.get_filename() for p in owner_mail.iter_attachments()] == ["1-1-1-2_정부조직_변천_검증항목.csv"]


def test_same_file_is_not_processed_twice(env: Path):
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    run(env, "run1")
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    pipeline, result = run(env, "run2")
    assert result["collect"] == {"new_files": 0, "already_processed": 1}
    assert "이미 처리한 파일" in (pipeline.run_dir / "요약.txt").read_text(encoding="utf-8")


def test_broken_submission_is_held(env: Path):
    make_sheet(
        env / "data" / "inbox" / "시험.xlsx",
        "시험 인원 현황",
        [
            ["기준년도", "계", "남", "여"],
            [2022, 100, 60, 40],
            [2023, 110, 60, 40],     # 합계 불일치
            [2023, 120, 70, 50],     # 연도 중복
            [2024, None, "많음", -5],  # 빈 칸, 문자, 음수
        ],
    )
    pipeline, result = run(env, "bad")
    rules = {(i["rule_id"], i["severity"]) for i in issues_of(pipeline)}
    assert ("R11", "오류 의심") in rules   # 계 ≠ 남+여
    assert ("R03", "오류 의심") in rules   # 2023 중복
    assert ("R04", "오류 의심") in rules   # '많음'
    assert ("R05", "확인 필요") in rules   # 빈 칸
    assert ("R06", "확인 필요") in rules   # 음수
    assert ("R07", "오류 의심") in rules   # 2025년 자료 없음
    assert db_rows(env, "SELECT COUNT(*) FROM observations") == [(0,)]
    assert db_rows(env, "SELECT status FROM submission_files") == [("보류",)]


def test_unregistered_sheet_and_changed_history(env: Path):
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    run(env, "run1")

    # 다음 제출에서 과거(2024년) 값이 바뀌고 열 하나가 추가됨 + 연결표에 없는 시트
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "그림4-1. 정부조직 변천"
    sheet.append(["기준년도", "부", "처", "청", "위원회", "실"])
    sheet.append([2024, 19, 4, 21, 8, 0])
    sheet.append([2025, 19, 6, 18, 8, 0])
    other = workbook.create_sheet("새 통계")
    other.append(["기준년도", "값"])
    other.append([2025, 1])
    workbook.save(env / "data" / "inbox" / "4._정부조직_수정.xlsx")

    pipeline, _ = run(env, "run2")
    issues = issues_of(pipeline)
    assert any(i["rule_id"] == "R09" and "20 → 21" in i["message"] for i in issues)
    assert any(i["rule_id"] == "R10" and "추가: 실" in i["message"] for i in issues)
    assert any(i["rule_id"] == "R12" and i["sheet_name"] == "새 통계" for i in issues)
    assert db_rows(env, "SELECT period, item, old_value_text, new_value_text FROM observation_revisions") == [("2024", "청", "20", "21")]
    assert db_rows(env, "SELECT value_text FROM observations WHERE period='2024' AND item='청'") == [("21",)]


def test_unreadable_file_does_not_stop_run(env: Path):
    (env / "data" / "inbox" / "깨진파일.xlsx").write_bytes(b"not an excel file")
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    pipeline, result = run(env, "mixed")
    assert any(i["rule_id"] == "R13" for i in issues_of(pipeline))
    statuses = {f["file_name"]: f["status"] for f in result["load"]["file_results"]}
    assert statuses == {"깨진파일.xlsx": "보류", FIXTURE.name: "일부 적재"}
