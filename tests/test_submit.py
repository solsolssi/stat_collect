"""제출 웹페이지 시험: 로그인, 업로드 → 제출 폴더 저장 → 미리 검증, 권한, 다음 정기 실행에서 적재."""

from __future__ import annotations

import http.cookiejar
import io
import shutil
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpipe.config import load_settings  # noqa: E402
from statpipe.pipeline import Pipeline  # noqa: E402
from statpipe.submit import Accounts, hash_password, verify_password  # noqa: E402
from statpipe.web import App, make_handler  # noqa: E402
from tests.test_status import FIXTURE, setup  # noqa: E402


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def client():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar


def call(opener, url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with opener.open(req) as r:
            return r.status, r.geturl(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, url, e.read().decode("utf-8", "replace")


def multipart(filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


@pytest.fixture()
def site(tmp_path: Path):
    env = setup(tmp_path, "2099-12-31")
    settings = load_settings(env / "config" / "settings.toml")
    app = App(settings)
    app.accounts.add("org", "password-1", name="조직 담당", email="org@example.go.kr")
    app.accounts.add("test", "password-2", name="시험 담당", email="test@example.go.kr")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", env, settings
    server.shutdown()


def login(base, username, password):
    opener, _ = client()
    form = urllib.parse.urlencode({"username": username, "password": password, "next": "/submit"}).encode()
    status, url, body = call(opener, base + "/login", form)
    return opener, status, url, body


def test_password_hash():
    stored = hash_password("abc12345")
    assert verify_password("abc12345", stored) and not verify_password("wrong", stored)
    assert "abc12345" not in stored


def test_login_required_and_wrong_password(site):
    base, _, _ = site
    opener, _ = client()
    no_follow = urllib.request.build_opener(NoRedirect)
    status, _, _ = call(no_follow, base + "/")
    assert status == 303                       # 로그인 화면으로
    assert call(no_follow, base + "/health")[0] == 200
    _, status, _, body = login(base, "org", "틀린비번")
    assert status == 401 and "맞지 않습니다" in body
    opener, status, url, body = login(base, "org", "password-1")
    assert status == 200 and url.endswith("/submit") and "조직 담당" in body and "내 담당 통계" in body
    assert "1-1-1-2" in body                     # 연결표에서 org 메일로 등록된 통계


def test_upload_preview_then_scheduled_load(site):
    base, env, settings = site
    opener, *_ = login(base, "org", "password-1")
    body, ctype = multipart("4. 정부조직.xlsx", FIXTURE.read_bytes())
    status, url, page = call(opener, base + "/submit", body, {"Content-Type": ctype})
    assert status == 200 and "/submit/1" in url
    assert "제출되었습니다" in page and "R08" in page and "1-1-1-2" in page and "건너뜀" in page
    saved = list((env / "data" / "inbox").glob("*_org_4. 정부조직.xlsx"))
    assert len(saved) == 1

    # 같은 파일을 또 올려도 제출 폴더에는 하나만
    status, url, page = call(opener, base + "/submit", body, {"Content-Type": ctype})
    assert "이미 제출되어" in page
    assert len(list((env / "data" / "inbox").glob("*.xlsx"))) == 1

    # 미리 검증은 DB에 적재하지 않는다 → 정기 실행에서 적재
    p = Pipeline(settings, "scheduled")
    assert p.db.query("SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
    p.run_all()
    assert p.db.query("SELECT COUNT(*) AS n FROM observations")[0]["n"] == 52

    # 적재 후 같은 파일 → '이미 처리됨'
    status, url, page = call(opener, base + "/submit", body, {"Content-Type": ctype})
    assert "이미 처리되었습니다" in page


def test_broken_file_and_errors_are_reported(site):
    base, env, _ = site
    opener, *_ = login(base, "test", "password-2")
    wb = Workbook()
    ws = wb.active
    ws.title = "시험 인원 현황"
    for row in [["기준년도", "계", "남", "여"], [2024, 100, 60, 40], [2025, 999, 60, 40]]:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    body, ctype = multipart("시험.xlsx", buf.getvalue())
    status, url, page = call(opener, base + "/submit", body, {"Content-Type": ctype})
    assert "오류 의심 항목이 있어" in page and "R11" in page and "보류" in page

    body, ctype = multipart("메모.txt", b"hello")
    status, _, page = call(opener, base + "/submit", body, {"Content-Type": ctype})
    assert status == 400 and ".xlsx" in page
    body, ctype = multipart("가짜.xlsx", b"not excel")
    status, _, page = call(opener, base + "/submit", body, {"Content-Type": ctype})
    assert status == 400 and "엑셀 파일 형식이 아닙니다" in page


def test_users_cannot_see_others_submissions(site):
    base, _, _ = site
    org, *_ = login(base, "org", "password-1")
    body, ctype = multipart("4. 정부조직.xlsx", FIXTURE.read_bytes())
    call(org, base + "/submit", body, {"Content-Type": ctype})
    other, *_ = login(base, "test", "password-2")
    assert call(other, base + "/submit/1")[0] == 404
    status, _, page = call(other, base + "/submit")
    assert "4. 정부조직.xlsx" not in page
    # 로그아웃하면 다시 로그인 필요
    call(other, base + "/logout")
    no_follow = urllib.request.build_opener(NoRedirect)
    assert call(no_follow, base + "/submit")[0] == 303


def test_open_redirect_blocked(site):
    base, _, _ = site
    opener, _ = client()
    no_follow = urllib.request.build_opener(NoRedirect, urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    form = urllib.parse.urlencode({"username": "org", "password": "password-1", "next": "//evil.example/x"}).encode()
    req = urllib.request.Request(base + "/login", data=form)
    try:
        no_follow.open(req)
    except urllib.error.HTTPError as e:
        assert e.code == 303 and e.headers["Location"] == "/submit"


def test_login_lockout_after_repeated_failures(site):
    base, _, _ = site
    for _ in range(5):
        login(base, "test", "wrong-password")
    _, status, _, body = login(base, "test", "password-2")      # 맞는 비밀번호여도 잠시 막힘
    assert status == 401 and "막혔습니다" in body
    _, status, _, _ = login(base, "org", "password-1")           # 다른 계정은 영향 없음
    assert status == 200
