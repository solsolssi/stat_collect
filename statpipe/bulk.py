"""통합개방관리시스템 일괄등록 파일 만들기.

적재된 값(observations)으로 통계마다 일괄등록 엑셀을 하나씩 만든다.
형식은 사이트에서 내려받는 일괄등록 파일과 같다: 시트 하나, 시트 이름 = 통계 시트 이름,
첫 행 '기준년도' + 항목들, 그 아래 연도별 값(기준년도는 글자, 값은 숫자).

사이트에서는 통계를 하나씩 눌러 들어가 올려야 하므로, 파일과 함께 '업로드 순서표'를 만든다.
순서표에는 올린 뒤 표시할 수 있는 '업로드 완료' 칸이 있다.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from statpipe.db import Database
from statpipe.registry import Registry

INVALID_SHEET_CHARS = re.compile(r"[\[\]\*\?/\\:]")
INVALID_FILE_CHARS = re.compile(r"[^\w\s.\-]", re.UNICODE)
ORDER_SHEET_NAME = "업로드 순서표"


def code_key(code: str) -> list[Any]:
    """'1-1-1-10'이 '1-1-1-2' 뒤에 오도록 숫자 단위로 정렬."""
    return [(0, int(part)) if part.isdigit() else (1, part) for part in re.split(r"[-.]", code or "")]


def safe_sheet_title(name: str) -> str:
    title = INVALID_SHEET_CHARS.sub(" ", name or "").strip() or "Sheet1"
    return title[:31]


def file_name_for(code: str, title: str) -> str:
    base = INVALID_FILE_CHARS.sub(" ", f"{code}_{title}" if title else code)
    base = re.sub(r"\s+", " ", base).strip().replace(" ", "_")
    return f"{base[:80]}.xlsx"


def _number(value_num: Any, value_text: Any) -> Any:
    if value_num is None:
        return value_text if value_text is not None else None
    number = float(value_num)
    return int(number) if number.is_integer() else number


def table_data(db: Database, code: str) -> dict[str, Any] | None:
    rows = db.query(
        "SELECT period, item, value_text, value_num, loaded_at FROM observations WHERE yearbook_code = ?", (code,)
    )
    if not rows:
        return None
    columns = db.structure(code) or []
    for item in sorted({r["item"] for r in rows}):   # 구조 기록에 없는 항목이 있으면 뒤에 붙인다
        if item not in columns:
            columns.append(item)
    grid: dict[str, dict[str, Any]] = {}
    for r in rows:
        grid.setdefault(str(r["period"]), {})[r["item"]] = _number(r["value_num"], r["value_text"])
    structure = db.query("SELECT sheet_name FROM table_structures WHERE yearbook_code = ?", (code,))
    return {
        "columns": columns,
        "periods": sorted(grid),
        "grid": grid,
        "cells": len(rows),
        "loaded_at": max((r["loaded_at"] or "") for r in rows),
        "sheet_name": structure[0]["sheet_name"] if structure else "",
    }


def table_workbook(code: str, data: dict[str, Any], sheet_name: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = safe_sheet_title(sheet_name or code)
    ws.append(["기준년도", *data["columns"]])
    for period in data["periods"]:
        values = data["grid"][period]
        ws.append([str(period), *[values.get(c) for c in data["columns"]]])
    ws.column_dimensions["A"].width = 12
    for index in range(2, len(data["columns"]) + 2):
        ws.column_dimensions[get_column_letter(index)].width = 14
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def exportable_codes(db: Database) -> list[str]:
    return sorted({r["yearbook_code"] for r in db.query("SELECT DISTINCT yearbook_code FROM observations")}, key=code_key)


def build(db: Database, registry: Registry, codes: list[str] | None = None, *,
          stat_rows: list[dict[str, Any]] | None = None) -> tuple[bytes, list[dict[str, Any]]]:
    """일괄등록 파일 묶음(zip)과 순서표 행 목록을 돌려준다. codes가 없으면 값이 있는 모든 통계."""
    codes = sorted(set(codes) if codes is not None else set(exportable_codes(db)), key=code_key)
    states = {r["yearbook_code"]: r["state"] for r in (stat_rows or [])}
    order: list[dict[str, Any]] = []
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for code in codes:
            data = table_data(db, code)
            if data is None:
                continue
            entry = registry.by_code(code)
            title = entry.title if entry and entry.title else ""
            sheet = (entry.sheet_name if entry else "") or data["sheet_name"] or code
            name = file_name_for(code, title)
            zf.writestr(name, table_workbook(code, data, sheet))
            periods = data["periods"]
            order.append({
                "순서": len(order) + 1,
                "연보 표 번호": code,
                "통계명": title,
                "시트 이름": sheet,
                "파일명": name,
                "기준년도": f"{periods[0]}~{periods[-1]}" if periods else "",
                "최신 연도": periods[-1] if periods else "",
                "연도 수": len(periods),
                "값 칸 수": data["cells"],
                "최근 적재": data["loaded_at"],
                "제출 현황": states.get(code, ""),
                "업로드 완료": "",
                "비고": "",
            })
        zf.writestr("00_업로드_순서표.xlsx", order_workbook(order))
    return archive.getvalue(), order


def order_workbook(order: list[dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = ORDER_SHEET_NAME
    headers = ["순서", "연보 표 번호", "통계명", "시트 이름", "파일명", "기준년도", "최신 연도", "연도 수", "값 칸 수",
               "최근 적재", "제출 현황", "업로드 완료", "비고"]
    ws.append([f"통합개방관리시스템 일괄등록 순서표 · 만든 시각 {datetime.now():%Y-%m-%d %H:%M} · {len(order)}건"])
    ws.append(["사이트에서 통계를 하나씩 눌러 들어가 같은 파일명의 엑셀을 올리고, '업로드 완료' 칸에 O를 적어 두세요."])
    ws.append(headers)
    header_row = ws.max_row
    for row in order:
        ws.append([row.get(h, "") for h in headers])
    ws["A1"].font = Font(bold=True, size=12)
    ws["A2"].font = Font(color="666666")
    fill = PatternFill("solid", fgColor="EEF2F7")
    for cell in ws[header_row]:
        cell.font = Font(bold=True)
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center")
    widths = [6, 14, 30, 30, 40, 12, 9, 8, 9, 20, 18, 11, 20]
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = ws.cell(header_row + 1, 1)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def write_for_run(db: Database, registry: Registry, codes: list[str], run_dir: Path) -> str | None:
    """정기 실행의 적재 단계에서: 이번에 적재한 통계만 묶어 실행 폴더에 둔다."""
    if not codes:
        return None
    data, order = build(db, registry, codes)
    if not order:
        return None
    path = run_dir / f"일괄등록_{run_dir.name}.zip"
    path.write_bytes(data)
    return str(path)
