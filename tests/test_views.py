"""Superset용 조회 뷰 시험: SQL로 계산한 제출 현황이 프로그램(status.py) 결과와 같아야 한다."""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openpyxl import Workbook  # noqa: E402

from statpipe.config import load_settings  # noqa: E402
from statpipe.pipeline import Pipeline  # noqa: E402
from statpipe.status import compute  # noqa: E402
from tests.test_status import FIXTURE, bad_file, setup  # noqa: E402


def rows(env: Path, sql: str) -> list[dict]:
    with sqlite3.connect(env / "data" / "statpipe.db") as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql).fetchall()]


def test_views_match_program(tmp_path: Path):
    env = setup(tmp_path, "2027-01-31")
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    bad_file(env)
    settings = load_settings(env / "config" / "settings.toml")
    p = Pipeline(settings, "20261207-020000")
    p.run_all()

    sql_status = {r["yearbook_code"]: r["state"] for r in rows(env, "SELECT * FROM v_stat_status")}
    py_status = {r["yearbook_code"]: r["state"] for r in compute(p.db, p.registry, 2025)}
    assert sql_status == py_status == {
        "1-1-1-2": "제출 완료(확인 필요)", "9-9-9-1": "보류(수정 필요)", "9-9-9-2": "미제출"}
    status_row = next(r for r in rows(env, "SELECT * FROM v_stat_status") if r["yearbook_code"] == "1-1-1-2")
    assert status_row["target_year"] == "2025" and status_row["deadline"] == "2027-01-31"
    assert status_row["chapter"] == "1장" and status_row["latest_period"] == "2025" and status_row["value_count"] == 52

    issues = rows(env, "SELECT * FROM v_issues")
    assert {i["rule_name"] for i in issues} >= {"합계 불일치", "전년 대비 증감", "범위 밖 시트"}
    assert all(i["run_date"] and len(i["run_date"]) == 10 for i in issues)

    obs = rows(env, "SELECT * FROM v_observations WHERE yearbook_code='1-1-1-2' AND item='처' ORDER BY year")
    assert [o["year"] for o in obs][:2] == [2013, 2014] and obs[-1]["value_num"] == 6.0 and obs[0]["title"] == "정부조직 변천"

    summary = rows(env, "SELECT * FROM v_run_summary")
    assert summary == [{
        "run_id": "20261207-020000", "run_date": summary[0]["run_date"], "files": 2, "tables": 3,
        "loaded_tables": 1, "held_tables": 1, "skipped_tables": 1, "errors": 1, "warnings": 2}]


def test_views_follow_resubmission_and_registry_changes(tmp_path: Path):
    env = setup(tmp_path)
    bad_file(env)
    settings = load_settings(env / "config" / "settings.toml")
    Pipeline(settings, "r1").run_all()
    wb = Workbook()
    ws = wb.active
    ws.title = "시험 인원 현황"
    for row in [["기준년도", "계", "남", "여"], [2024, 100, 60, 40], [2025, 110, 60, 50]]:
        ws.append(row)
    wb.save(env / "data" / "inbox" / "시험_수정.xlsx")
    Pipeline(settings, "r2").run_all()
    state = {r["yearbook_code"]: r["state"] for r in rows(env, "SELECT * FROM v_stat_status")}
    assert state["9-9-9-1"] == "제출 완료"

    # 연결표에서 통계를 빼면 다음 실행부터 현황에서도 빠진다
    reg = env / "config" / "registry.csv"
    reg.write_text("\n".join(l for l in reg.read_text(encoding="utf-8").splitlines() if "9-9-9-2" not in l) + "\n", encoding="utf-8")
    Pipeline(load_settings(env / "config" / "settings.toml"), "r3")
    assert "9-9-9-2" not in {r["yearbook_code"] for r in rows(env, "SELECT * FROM v_stat_status")}
    # 첫 제출은 보류돼 적재되지 않았으므로 값 수정 이력은 없다
    assert rows(env, "SELECT COUNT(*) AS n FROM v_revisions")[0]["n"] == 0
