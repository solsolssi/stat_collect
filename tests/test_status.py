"""제출 현황(미제출·보류)과 마감 독촉 메일 시험."""

from __future__ import annotations

import email
import shutil
import sys
from datetime import date, timedelta
from email import policy
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpipe.config import load_settings  # noqa: E402
from statpipe.pipeline import Pipeline  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "4._정부조직.xlsx"
REGISTRY = """sheet_name,yearbook_code,title,unit,base_date,source,owner_email,growth_threshold,total_rule
그림4-1. 정부조직 변천,1-1-1-2,정부조직 변천,-,,,org@example.go.kr,,
시험 인원 현황,9-9-9-1,시험 인원 현황,명,,,test@example.go.kr,,계=남+여
아직 안 낸 통계,9-9-9-2,아직 안 낸 통계,건,,,late@example.go.kr,,
"""


def setup(tmp_path: Path, deadline: str = "") -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "registry.csv").write_text(REGISTRY, encoding="utf-8")
    (tmp_path / "config" / "settings.toml").write_text(
        f"""
[paths]
inbox = "data/inbox"
runs = "data/runs"
archive = "data/archive"
registry = "config/registry.csv"
[database]
url = "sqlite:///data/statpipe.db"
[validation]
target_year = 2025
[season]
deadline = "{deadline}"
reminder_days = [7, 3, 1]
[mail]
enabled = false
admin = ["admin@example.go.kr"]
[trigger]
mode = "off"
""",
        encoding="utf-8",
    )
    (tmp_path / "data" / "inbox").mkdir(parents=True)
    return tmp_path


def pipeline(env: Path, run_id: str) -> Pipeline:
    return Pipeline(load_settings(env / "config" / "settings.toml"), run_id)


def outbox(p: Pipeline) -> list[email.message.EmailMessage]:
    return [email.message_from_bytes(f.read_bytes(), policy=policy.default)
            for f in sorted((p.run_dir / "outbox").glob("*.eml"))]


def bad_file(env: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "시험 인원 현황"
    for row in [["기준년도", "계", "남", "여"], [2024, 100, 60, 40], [2025, 999, 60, 40]]:
        ws.append(row)
    wb.save(env / "data" / "inbox" / "시험.xlsx")


def test_status_in_summary_reflects_this_run(tmp_path: Path):
    env = setup(tmp_path)
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    bad_file(env)
    p = pipeline(env, "r1")
    p.run_all()
    summary = (p.run_dir / "요약.txt").read_text(encoding="utf-8")
    # 알림은 적재 전에 돌지만, 이번에 적재될 1-1-1-2는 완료로 잡혀야 한다.
    assert "완료 0 · 완료(확인 필요) 1 · 보류 1 · 미제출 1" in summary
    assert "- 9-9-9-2 아직 안 낸 통계 · late@example.go.kr" in summary
    status_csv = (p.run_dir / "제출현황.csv").read_text(encoding="utf-8-sig").splitlines()
    assert status_csv[0].startswith("상태,연보 표 번호")
    assert [line.split(",")[0] for line in status_csv[1:]] == ["미제출", "보류(수정 필요)", "제출 완료(확인 필요)"]

    # 적재 후 DB 기준으로 다시 계산해도 같다
    from statpipe.status import compute
    rows = {r["yearbook_code"]: r["state"] for r in compute(p.db, p.registry, 2025)}
    assert rows == {"1-1-1-2": "제출 완료(확인 필요)", "9-9-9-1": "보류(수정 필요)", "9-9-9-2": "미제출"}


def test_resubmission_clears_hold(tmp_path: Path):
    env = setup(tmp_path)
    bad_file(env)
    pipeline(env, "r1").run_all()
    wb = Workbook()
    ws = wb.active
    ws.title = "시험 인원 현황"
    for row in [["기준년도", "계", "남", "여"], [2024, 100, 60, 40], [2025, 110, 60, 50]]:
        ws.append(row)
    wb.save(env / "data" / "inbox" / "시험_수정.xlsx")
    p = pipeline(env, "r2")
    p.run_all()
    from statpipe.status import compute
    rows = {r["yearbook_code"]: r["state"] for r in compute(p.db, p.registry, 2025)}
    assert rows["9-9-9-1"] == "제출 완료"


def test_daily_status_mail_and_reminder_without_new_files(tmp_path: Path):
    deadline = (date.today() + timedelta(days=3)).isoformat()
    env = setup(tmp_path, deadline)
    p = pipeline(env, "quiet")
    result = p.run_all()
    assert result["collect"]["new_files"] == 0
    assert result["notify"]["reminders"] == 3          # 담당자 3명 모두 미제출
    messages = outbox(p)
    subjects = [m["Subject"] for m in messages]
    assert subjects[0].startswith("[통계수집·검수] quiet 결과") and "미제출 3건" in subjects[0] and "D-3" in subjects[0]
    reminder = next(m for m in messages if m["To"] == "late@example.go.kr")
    assert "D-3" in reminder["Subject"]
    assert "9-9-9-2 아직 안 낸 통계" in reminder.get_content()


def test_no_mail_outside_season_without_files(tmp_path: Path):
    env = setup(tmp_path)  # 마감일 없음
    p = pipeline(env, "idle")
    result = p.run_all()
    assert result["notify"]["messages"] == 0
    assert not (p.run_dir / "outbox").exists()


def test_no_reminder_on_other_days(tmp_path: Path):
    env = setup(tmp_path, (date.today() + timedelta(days=5)).isoformat())
    p = pipeline(env, "d5")
    result = p.run_all()
    assert result["notify"]["reminders"] == 0
    assert result["notify"]["messages"] == 1           # 관리자 현황 메일만


def test_reminder_splits_missing_and_held_per_owner(tmp_path: Path):
    """독촉 메일: 담당자마다 자기 통계만, 미제출과 보류를 나눠 적고 보류는 오류 수를 붙인다."""
    from statpipe import notify
    from statpipe.status import compute
    env = setup(tmp_path, (date.today() + timedelta(days=3)).isoformat())
    bad_file(env)
    p = pipeline(env, "r1")
    p.run_all()
    rows = compute(p.db, p.registry, 2025)
    mail = p.settings.mail
    mail.submit_url = "https://example/submit"
    messages = {m["To"]: m for m in notify.owner_reminders(rows, mail=mail, season=p.settings.season, instant=True)}

    held = messages["test@example.go.kr"]
    body = held.get_content()
    assert held["Subject"] == "[통계수집·검수] 제출 마감 D-3 안내 (보류 1건)"
    assert "고쳐서 다시 내야 하는 통계 (1건)" in body and "아직 제출하지 않은 통계" not in body
    errors = next(r for r in rows if r["yearbook_code"] == "9-9-9-1")["last_errors"]
    assert errors and f"- 9-9-9-1 시험 인원 현황 — 오류 의심 {errors}건으로 보류" in body
    assert "9-9-9-2" not in body and "1-1-1-2" not in body             # 다른 담당자 통계 없음
    assert "제출하면 바로 검증·적재" in body and "새벽 2시" not in body
    assert "한글 원고(.hwpx)" in body and "https://example/submit" in body

    missing = messages["late@example.go.kr"].get_content()
    assert "아직 제출하지 않은 통계 (1건)\n- 9-9-9-2 아직 안 낸 통계\n" in missing   # 시트 이름이 통계명과 같으면 생략
