"""검수 보조 프로그램(statyearbook-) 연동.

통과 대상 표들을 그 프로그램의 '완성 연보 엑셀' 형식(메타데이터 줄 + '표' 줄 + 본문)으로
묶어 올리고, 계산 검수(합계·비율·증감률·이상치·메타정보)를 돌린 뒤 결과 리포트(zip)를 받는다.

사용하는 API (검수 프로그램 backend/app/api/routes.py):
  POST /api/imports?filename=&year=&title=      본문: 엑셀 파일 바이트
  GET  /api/imports/{job_id}                    status: queued/running/completed/failed
  POST /api/validation/jobs?report_id=          본문: {"selected_rule_keys": [...]}
  GET  /api/validation/jobs/{job_id}            status: queued/running/completed/stopped/failed
  GET  /api/reports/{report_id}/validation-report   결과 엑셀 묶음(zip)
  DELETE /api/reports/{report_id}               (선택) 임시 연보 삭제
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from statpipe.config import YearbookApiSettings
from statpipe.models import TableData
from statpipe.registry import Registry


class YearbookApiError(RuntimeError):
    pass


def safe_sheet_title(code: str, used: set[str]) -> str:
    base = "".join(ch for ch in code if ch not in '[]:*?/\\')[:28] or "표"
    title, n = base, 2
    while title in used:
        title, n = f"{base}_{n}", n + 1
    used.add(title)
    return title


def build_review_workbook(tables: list[TableData], registry: Registry, path: Path) -> Path:
    """검수 프로그램의 엑셀 해석기(excel_importer)가 읽는 형식으로 표들을 한 파일에 담는다."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    used: set[str] = set()
    for table in tables:
        entry = registry.find(table.sheet_name)
        sheet = workbook.create_sheet(safe_sheet_title(table.yearbook_code, used))
        meta = [
            ("표 번호", table.yearbook_code),
            ("표 제목", table.title),
            ("단위", entry.unit if entry else ""),
            ("기준일", entry.base_date if entry else ""),
            ("출처", entry.source if entry else ""),
        ]
        for label, value in meta:
            if value:
                sheet.append([label, value])
        sheet.append([])
        sheet.append(["표"])
        sheet.append(["기준년도", *table.columns])
        for row in table.rows:
            values: list[Any] = [row["period"]]
            for column in table.columns:
                cell = row["values"].get(column, {})
                values.append(cell.get("num") if cell.get("kind") == "number" else cell.get("text", ""))
            sheet.append(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


class YearbookClient:
    def __init__(self, settings: YearbookApiSettings):
        self.settings = settings
        self.base = settings.base_url.rstrip("/")

    def _request(self, method: str, path: str, *, query: dict | None = None, body: bytes | None = None,
                 content_type: str | None = None) -> tuple[int, bytes, str]:
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query, doseq=True)
        request = urllib.request.Request(url, data=body, method=method)
        if content_type:
            request.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.status, response.read(), response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            raise YearbookApiError(f"{method} {path} 실패 ({error.code}): {detail}") from error
        except urllib.error.URLError as error:
            raise YearbookApiError(f"검수 프로그램({self.base})에 연결할 수 없습니다: {error.reason}") from error

    def _json(self, method: str, path: str, **kwargs) -> dict:
        _, body, _ = self._request(method, path, **kwargs)
        return json.loads(body.decode("utf-8"))

    def _wait(self, path: str, done: set[str], what: str) -> dict:
        deadline = time.monotonic() + self.settings.timeout_seconds
        while True:
            job = self._json("GET", path)
            status = job.get("status")
            if status in done:
                return job
            if time.monotonic() > deadline:
                raise YearbookApiError(f"{what} 작업이 {self.settings.timeout_seconds:.0f}초 안에 끝나지 않았습니다.")
            time.sleep(self.settings.poll_seconds)

    def health(self) -> bool:
        try:
            status, _, _ = self._request("GET", "/health")
            return status == 200
        except YearbookApiError:
            return False

    def review(self, workbook_path: Path, *, year: int, title: str, out_dir: Path) -> dict[str, Any]:
        """올리기 → 가져오기 완료 대기 → 검수 실행 → 완료 대기 → 리포트 내려받기."""
        job = self._json(
            "POST",
            "/api/imports",
            query={"filename": workbook_path.name, "year": year, "title": title},
            body=workbook_path.read_bytes(),
            content_type="application/octet-stream",
        )
        job = self._wait(f"/api/imports/{job['id']}", {"completed", "failed"}, "연보 가져오기")
        if job["status"] != "completed" or not job.get("report_id"):
            raise YearbookApiError(f"연보 가져오기 실패: {job.get('error_message') or job.get('current_stage')}")
        report_id = int(job["report_id"])

        validation = self._json(
            "POST",
            "/api/validation/jobs",
            query={"report_id": report_id},
            body=json.dumps({"selected_rule_keys": list(self.settings.rule_keys), "include_llm": False}).encode("utf-8"),
            content_type="application/json",
        )
        validation = self._wait(f"/api/validation/jobs/{validation['id']}", {"completed", "stopped", "failed"}, "검수")
        if validation["status"] != "completed":
            raise YearbookApiError(f"검수 실패: {validation.get('error_message') or validation['status']}")
        result = validation.get("result") or {}

        report_path = None
        if int(result.get("issues") or 0) > 0:
            _, body, _ = self._request("GET", f"/api/reports/{report_id}/validation-report")
            report_path = out_dir / f"검수프로그램_리포트_{report_id}.zip"
            report_path.write_bytes(body)

        if self.settings.delete_report_after:
            self._request("DELETE", f"/api/reports/{report_id}")

        return {
            "report_id": report_id,
            "validation_job_id": validation["id"],
            "tables": result.get("tables"),
            "issues": int(result.get("issues") or 0),
            "report_path": str(report_path) if report_path else "",
        }
