"""일괄등록 파일 내보내기 + 현황 화면의 수동 독촉 메일 시험."""

from __future__ import annotations

import email
import io
import zipfile
from email import policy

from openpyxl import load_workbook

from statpipe.config import load_settings
from statpipe.web import App
from tests.test_web import FIXTURE, get, site  # noqa: F401  (fixture 재사용)


def test_export_zip_matches_bulk_format(site: str):
    status, ctype, body = get(site + "/export/all.zip")
    assert status == 200 and "zip" in ctype
    zf = zipfile.ZipFile(io.BytesIO(body))
    names = zf.namelist()
    assert "00_업로드_순서표.xlsx" in names
    bulk_name = next(n for n in names if n.startswith("1-1-1-2_"))
    ws = load_workbook(io.BytesIO(zf.read(bulk_name))).active
    original = load_workbook(FIXTURE).worksheets[0]
    assert ws.title == original.title
    produced = [list(r) for r in ws.iter_rows(values_only=True)]
    expected = [list(r) for r in original.iter_rows(values_only=True)]
    assert produced[0] == expected[0]
    assert sorted(produced[1:]) == sorted(expected[1:])
    order = load_workbook(io.BytesIO(zf.read("00_업로드_순서표.xlsx"))).active
    rows = [r for r in order.iter_rows(values_only=True)]
    assert rows[2][0] == "순서" and any(r[1] == "1-1-1-2" for r in rows[3:])


def test_export_page_and_single_file(site: str):
    _, _, body = get(site + "/export")
    assert "일괄등록" in body.decode("utf-8")
    status, ctype, data = get(site + "/export/file/1-1-1-2")
    assert status == 200 and "spreadsheet" in ctype
    assert get(site + "/export/file/9-9-9-404")[0] == 404


def test_run_folder_gets_bulk_zip(site: str, tmp_path_factory):
    _, _, body = get(site + "/runs/20261207-020000")
    assert "일괄등록_20261207-020000.zip" in body.decode("utf-8")


def test_home_shows_schedule_notice_and_remind_button(site: str):
    text = get(site + "/")[2].decode("utf-8")
    assert "새벽 2시" in text and "/remind" in text
    page = get(site + "/remind")[2].decode("utf-8")
    assert "독촉 메일" in page and "메일 발송이 꺼져 있습니다" in page   # 시험 설정은 메일 꺼짐


def test_send_reminders_records_and_writes(tmp_path):
    from tests.test_status import setup
    from tests.test_web import bad_file  # noqa: F401
    env = setup(tmp_path, "2099-12-31")
    settings = load_settings(env / "config" / "settings.toml")
    settings.mail.submit_url = "https://example/submit"
    app = App(settings)
    targets = app.remind_page()
    assert "받는 사람" in targets
    from statpipe import notify
    expected = str(len(notify.reminder_targets(app.stat_rows())))
    ok, message = app.send_reminders({"username": "admin", "is_admin": 1}, expected)
    assert ok, message
    outbox = sorted((settings.runs / "manual_outbox").glob("*.eml"))
    assert outbox
    first = email.message_from_bytes(outbox[0].read_bytes(), policy=policy.default)
    assert "제출 마감" in first["Subject"] and "https://example/submit" in first.get_content()
    log = app.db.query("SELECT * FROM mail_log")
    assert log and log[0]["kind"] == "수동 독촉"
    ok, message = app.send_reminders({"username": "admin", "is_admin": 1}, "999")
    assert not ok and "바뀌었습니다" in message
