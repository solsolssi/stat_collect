"""검수 보조 프로그램 연동 시험.

1) 만든 엑셀이 검수 프로그램의 실제 해석기(excel_importer.parse_excel)로 읽히는지
   - 환경변수 STATYEARBOOK_BACKEND 에 검수 프로그램의 backend 폴더 경로가 있을 때만 실행
2) 가짜 API 서버로 올리기 → 검수 → 리포트 받기 흐름
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from statpipe.config import YearbookApiSettings  # noqa: E402
from statpipe.models import CollectedFile  # noqa: E402
from statpipe.registry import Registry, RegistryEntry  # noqa: E402
from statpipe.transform import transform_file  # noqa: E402
from statpipe.yearbook_client import YearbookClient, build_review_workbook  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "4._정부조직.xlsx"
REGISTRY = Registry([RegistryEntry(sheet_name="그림4-1. 정부조직 변천", yearbook_code="1-1-1-2", title="정부조직 변천", unit="-")])


def series_tables(tmp_path: Path):
    work = tmp_path / FIXTURE.name
    shutil.copy(FIXTURE, work)
    collected = CollectedFile(FIXTURE.name, "hash", str(work), str(work))
    return [t for t in transform_file(collected, REGISTRY, ["-"]) if t.kind == "series"]


@pytest.mark.skipif(not os.environ.get("STATYEARBOOK_BACKEND"), reason="검수 프로그램 backend 경로가 없음")
def test_review_workbook_is_readable_by_yearbook_program(tmp_path: Path):
    sys.path.insert(0, os.environ["STATYEARBOOK_BACKEND"])
    from app.ingest.excel_importer import parse_excel

    path = build_review_workbook(series_tables(tmp_path), REGISTRY, tmp_path / "review.xlsx")
    parsed = parse_excel(path)
    assert len(parsed) == 1
    table = parsed[0]
    assert table.code == "1-1-1-2"
    assert table.title == "정부조직 변천"
    flat = [[str(v) for v in row] for row in table.matrix] if hasattr(table, "matrix") else None
    if flat is not None:
        assert flat[0] == ["기준년도", "부", "처", "청", "위원회"]
        assert flat[-1] == ["2025", "19", "6", "18", "8"]


class FakeYearbookApi(BaseHTTPRequestHandler):
    calls: list[str] = []
    uploaded: bytes = b""

    def log_message(self, *args):  # 조용히
        pass

    def _json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        FakeYearbookApi.calls.append("GET " + self.path)
        if self.path == "/health":
            return self._json({"status": "ok"})
        if self.path.startswith("/api/imports/7"):
            return self._json({"id": 7, "status": "completed", "report_id": 42})
        if self.path.startswith("/api/validation/jobs/9"):
            return self._json({"id": 9, "status": "completed", "result": {"tables": 1, "issues": 3}})
        if self.path.startswith("/api/reports/42/validation-report"):
            body = b"PK\x05\x06" + b"\x00" * 18
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        self._json({"detail": "not found"}, 404)

    def do_POST(self):
        FakeYearbookApi.calls.append("POST " + self.path)
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        if self.path.startswith("/api/imports"):
            FakeYearbookApi.uploaded = body
            return self._json({"id": 7, "status": "queued"}, 202)
        if self.path.startswith("/api/validation/jobs"):
            assert json.loads(body)["selected_rule_keys"] == ["sum", "growth_rate"]
            return self._json({"id": 9, "status": "queued"}, 202)
        self._json({"detail": "not found"}, 404)


def test_client_full_flow_against_fake_server(tmp_path: Path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeYearbookApi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        settings = YearbookApiSettings(
            enabled=True,
            base_url=f"http://127.0.0.1:{server.server_port}",
            rule_keys=["sum", "growth_rate"],
            poll_seconds=0.01,
            timeout_seconds=5,
        )
        client = YearbookClient(settings)
        assert client.health()
        workbook = build_review_workbook(series_tables(tmp_path), REGISTRY, tmp_path / "review.xlsx")
        result = client.review(workbook, year=2026, title="시험", out_dir=tmp_path)
    finally:
        server.shutdown()

    assert result["report_id"] == 42 and result["issues"] == 3
    assert Path(result["report_path"]).exists()
    assert FakeYearbookApi.uploaded == workbook.read_bytes()
    assert any(call.startswith("POST /api/imports?filename=review.xlsx&year=2026") for call in FakeYearbookApi.calls)
    assert "POST /api/validation/jobs?report_id=42" in FakeYearbookApi.calls


def test_client_reports_unreachable_server():
    client = YearbookClient(YearbookApiSettings(base_url="http://127.0.0.1:9", timeout_seconds=1))
    assert client.health() is False
