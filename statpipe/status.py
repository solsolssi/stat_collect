"""통계별 제출 현황: 연결표에 등록된 통계마다 이번 시즌 상태를 계산한다.

상태
  제출 완료              최신 연도 자료가 적재됨
  제출 완료(확인 필요)    적재됐지만 마지막 제출에 '확인 필요' 항목이 있음
  보류(수정 필요)         마지막 제출이 '오류 의심'으로 보류됨
  미제출                 최신 연도 자료가 없고 보류된 제출도 없음

알림 단계는 적재 전에 돌기 때문에, 이번 실행에서 적재될 표(pending)를 미리 반영해서 계산한다.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from statpipe.db import Database
from statpipe.models import STATUS_ERROR, STATUS_OK, STATUS_SKIPPED, STATUS_WARNING, TableData
from statpipe.registry import Registry

STATE_DONE = "제출 완료"
STATE_DONE_CHECK = "제출 완료(확인 필요)"
STATE_HELD = "보류(수정 필요)"
STATE_MISSING = "미제출"
STATES = [STATE_MISSING, STATE_HELD, STATE_DONE_CHECK, STATE_DONE]

ACTION_LOAD = "적재"
ACTION_HOLD = "보류"
ACTION_NONE = "적재 안 함"


def action_for(table: TableData, load_on_warning: bool) -> str:
    if table.status == STATUS_SKIPPED or not table.yearbook_code:
        return ACTION_NONE
    if table.status == STATUS_OK or (table.status == STATUS_WARNING and load_on_warning):
        return ACTION_LOAD
    if table.status in {STATUS_ERROR, STATUS_WARNING}:
        return ACTION_HOLD
    return ACTION_NONE


def _state(has_target: bool, last: dict[str, Any] | None) -> str:
    if last and last.get("action") == ACTION_HOLD:
        return STATE_HELD
    if has_target:
        if last and last.get("action") == ACTION_LOAD and last.get("status") == STATUS_WARNING:
            return STATE_DONE_CHECK
        return STATE_DONE
    return STATE_MISSING


def compute(db: Database, registry: Registry, target_year: int, *, pending: list[TableData] | None = None,
            load_on_warning: bool = True, run_id: str = "") -> list[dict[str, Any]]:
    target = str(target_year)
    latest_period = {
        r["yearbook_code"]: r["latest"]
        for r in db.query("SELECT yearbook_code, MAX(period) AS latest FROM observations GROUP BY yearbook_code")
    }
    has_target = {r["yearbook_code"] for r in db.query("SELECT DISTINCT yearbook_code FROM observations WHERE period = ?", (target,))}
    last: dict[str, dict[str, Any]] = {}
    for row in db.query(
        "SELECT * FROM table_results WHERE yearbook_code IS NOT NULL AND yearbook_code <> '' ORDER BY processed_at, run_id"
    ):
        last[row["yearbook_code"]] = row

    # 이번 실행 결과를 미리 반영
    for table in pending or []:
        if not table.yearbook_code or table.status == STATUS_SKIPPED:
            continue
        action = action_for(table, load_on_warning)
        last[table.yearbook_code] = {
            "run_id": run_id,
            "file_name": table.file_name,
            "sheet_name": table.sheet_name,
            "status": table.status,
            "action": action,
            "processed_at": "(이번 실행)",
        }
        if action == ACTION_LOAD:
            periods = [row["period"] for row in table.rows if str(row["period"]).isdigit()]
            if target in periods:
                has_target.add(table.yearbook_code)
            if periods:
                latest_period[table.yearbook_code] = max([latest_period.get(table.yearbook_code) or "", *periods])

    rows = []
    for entry in registry.entries:
        code = entry.yearbook_code
        recent = last.get(code)
        rows.append(
            {
                "yearbook_code": code,
                "title": entry.title or entry.sheet_name,
                "sheet_name": entry.sheet_name,
                "owner_email": entry.owner_email,
                "owner_name": entry.owner_name,
                "state": _state(code in has_target, recent),
                "latest_period": latest_period.get(code) or "",
                "last_run_id": (recent or {}).get("run_id", ""),
                "last_file": (recent or {}).get("file_name", ""),
                "last_result": (recent or {}).get("status", ""),
                "last_processed_at": (recent or {}).get("processed_at", ""),
                "last_errors": (recent or {}).get("errors"),       # 이번 실행 결과는 아직 없음(None)
                "last_warnings": (recent or {}).get("warnings"),
            }
        )
    order = {state: i for i, state in enumerate(STATES)}
    rows.sort(key=lambda r: (order[r["state"]], r["yearbook_code"]))
    return rows


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {state: sum(1 for r in rows if r["state"] == state) for state in STATES}


CSV_COLUMNS = [
    ("state", "상태"),
    ("yearbook_code", "연보 표 번호"),
    ("title", "통계명"),
    ("sheet_name", "제출 시트 이름"),
    ("owner_email", "담당자"),
    ("latest_period", "적재된 최신 연도"),
    ("last_file", "마지막 제출 파일"),
    ("last_result", "마지막 검증 결과"),
    ("last_processed_at", "마지막 처리 시각"),
]


def write_csv(rows: list[dict[str, Any]], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in CSV_COLUMNS])
        for row in rows:
            writer.writerow([row.get(key, "") for key, _ in CSV_COLUMNS])
    return path
