"""현황 웹페이지 시험: 실제로 서버를 띄워 화면과 내려받기를 확인한다."""

from __future__ import annotations

import shutil
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpipe.config import load_settings  # noqa: E402
from statpipe.pipeline import Pipeline  # noqa: E402
from statpipe.web import App, make_handler  # noqa: E402
from tests.test_status import FIXTURE, bad_file, setup  # noqa: E402


@pytest.fixture()
def site(tmp_path: Path):
    env = setup(tmp_path, "2099-12-31")
    shutil.copy(FIXTURE, env / "data" / "inbox" / FIXTURE.name)
    bad_file(env)
    settings = load_settings(env / "config" / "settings.toml")
    Pipeline(settings, "20261207-020000").run_all()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(settings)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def get(url: str) -> tuple[int, str, bytes]:
    try:
        with urllib.request.urlopen(url) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read()
    except urllib.error.HTTPError as error:
        return error.code, "", error.read()


def test_home_shows_status_cards_and_rows(site: str):
    status, ctype, body = get(site + "/")
    text = body.decode("utf-8")
    assert status == 200 and "text/html" in ctype
    assert "제출 현황" in text and "D-" in text
    assert "1-1-1-2" in text and "9-9-9-1" in text and "9-9-9-2" in text
    status, _, body = get(site + "/?state=" + urllib.parse.quote("미제출"))
    filtered = body.decode("utf-8")
    assert "9-9-9-2" in filtered and 'href="/stat/1-1-1-2"' not in filtered


def test_run_detail_stat_detail_and_downloads(site: str):
    _, _, body = get(site + "/runs")
    assert "20261207-020000" in body.decode("utf-8")
    _, _, body = get(site + "/runs/20261207-020000")
    text = body.decode("utf-8")
    assert "표별 처리 결과" in text and "R11" in text and "오류목록.csv" in text
    _, _, body = get(site + "/stat/1-1-1-2")
    text = body.decode("utf-8")
    assert "적재된 값" in text and "2025" in text and "위원회" in text
    status, _, body = get(site + "/runs/20261207-020000/files/" + urllib.parse.quote("오류목록.csv"))
    assert status == 200 and body.startswith("﻿등급".encode("utf-8"))
    status, _, body = get(site + "/status.csv")
    assert status == 200 and "미제출".encode("utf-8") in body


def test_no_path_escape(site: str):
    assert get(site + "/runs/20261207-020000/files/..%2F..%2Fconfig%2Fsettings.toml")[0] == 404
    assert get(site + "/runs/..%2F..")[0] == 404
    assert get(site + "/stat/none")[0] == 404
