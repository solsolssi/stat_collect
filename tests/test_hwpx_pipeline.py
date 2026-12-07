"""한글 원고 제출 → 즉시 실행 → 제출 현황 반영, 가상 담당자 명단, 가상 주소 메일 보관 시험."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from statpipe import notify, owners, status, submit, trigger
from statpipe.config import MailSettings, load_settings
from statpipe.db import Database
from statpipe.registry import Registry
from tests.test_hwpx_upload import HWPX
from tests.test_status import setup


def make(tmp_path: Path, mode: str = "direct"):
    env = setup(tmp_path)
    settings = load_settings(env / "config" / "settings.toml")
    settings.trigger.mode = mode
    settings.trigger.airflow_bin = str(tmp_path / "no-airflow")
    db = Database(settings.database_url)
    db.init_schema()
    return settings, db


def test_hwpx_submission_runs_pipeline_and_updates_status(tmp_path):
    settings, db = make(tmp_path)
    sid = submit.save_and_preview(settings, db, username="kim", original_name=HWPX.name, data=HWPX.read_bytes())
    # 제출하자마자 연결표·담당자 명단이 채워진다
    registry = Registry.load(settings.registry)
    entry = registry.by_code("1-1-1-2")
    assert entry and entry.title == "정부조직 변천" and entry.unit == "개" and entry.owner_name.endswith("김일표")
    people = owners.load(owners.path_for(settings.registry))
    assert {p["이름"] for p in people} == {"김일표", "김지하", "김연석"}
    assert all(p["메일"].endswith("@example.go.kr") for p in people)
    assert entry.owner_email == owners.find(people, "김일표")["메일"]
    before = {r["yearbook_code"]: r["state"] for r in status.compute(db, registry, 2025)}
    assert before["1-1-1-2"] == status.STATE_MISSING
    # Superset이 보는 DB 연결표와 미제출 집계도 실행을 기다리지 않고 바로 맞는다
    assert {r["yearbook_code"] for r in db.query("SELECT yearbook_code FROM stat_registry")} == {e.yearbook_code for e in registry.entries}
    view = {r["yearbook_code"]: r["state"] for r in db.query("SELECT yearbook_code, state FROM v_stat_status")}
    assert view["1-1-1-2"] == status.STATE_MISSING and len(view) == len(registry.entries)

    log_id = trigger.request(settings, db, submission_id=sid, by="kim", wait=True)
    log = db.query("SELECT * FROM trigger_log WHERE id = ?", (log_id,))[0]
    assert log["mode"] == "direct" and log["status"] == "완료", log["detail"]   # Airflow가 없으면 직접 실행
    rows = {r["yearbook_code"]: r for r in status.compute(db, Registry.load(settings.registry), 2025)}
    assert rows["1-1-1-2"]["state"] in {status.STATE_DONE, status.STATE_DONE_CHECK}
    assert rows["1-1-2"]["state"] in {status.STATE_DONE, status.STATE_DONE_CHECK}      # 항목형도 반영
    assert rows["1-1-1-2"]["latest_period"] == "2025"
    values = {r["item"]: r["value_text"] for r in db.query(
        "SELECT item, value_text FROM observations WHERE yearbook_code = '1-1-2' AND period = '2025'")}
    assert values["계 · 기관수"] == "534"
    # 비고 같은 글 열은 숫자 오류(R04)로 잡지 않는다
    issues = db.query("SELECT rule_id FROM validation_issues WHERE yearbook_code IN ('1-1-1-3', '1-1-3') AND rule_id = 'R04'")
    assert not issues
    assert not any(settings.inbox.glob("*.hwpx"))         # 처리 후 보관 폴더로 옮김


def test_off_mode_does_not_run(tmp_path):
    settings, db = make(tmp_path, mode="off")
    assert trigger.request(settings, db, submission_id=1, by="kim") is None


def test_fake_addresses_are_held_not_sent(tmp_path, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, message): sent.append(message)

    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    mail = MailSettings(enabled=True, smtp_host="smtp.test", sender="me@test.kr")
    def msg(to):
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = "t", "me@test.kr", to
        m.set_content("x")
        return m
    result = notify.deliver([msg("staff001@example.go.kr"), msg("real@korea.kr"), msg("real@korea.kr, staff002@example.go.kr")],
                            mail, tmp_path / "outbox")
    assert [m["To"] for m in sent] == ["real@korea.kr", "real@korea.kr"]
    assert result["held_fake_address"] == 2
    assert len(list((tmp_path / "outbox" / "가상주소_보관").glob("*.eml"))) == 2


def test_admin_nav_links_to_dashboard_by_host(tmp_path):
    from statpipe import web
    settings, _ = make(tmp_path)
    settings.web.dashboard_url = "https://host.example.ts.net/superset/dashboard/statpipe/"
    settings.web.dashboard_local_url = "http://127.0.0.1:8088/superset/dashboard/statpipe/"
    app = web.App(settings)
    assert app.dashboard_url("127.0.0.1:8050") == settings.web.dashboard_local_url
    assert app.dashboard_url("localhost:8050") == settings.web.dashboard_local_url
    assert app.dashboard_url("host.example.ts.net:8443") == settings.web.dashboard_url
    web._request.path = "/"
    web._request.dashboard = settings.web.dashboard_url
    web._request.user = {"username": "admin", "is_admin": 1}
    assert settings.web.dashboard_url in web.page("t", "")
    web._request.user = {"username": "kim", "is_admin": 0}     # 일반 제출자에게는 보이지 않는다
    assert "/superset/" not in web.page("t", "")
    web._request.user = None
