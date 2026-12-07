"""② 변환: 제출 엑셀의 시트를 '기준년도 × 항목' 표준 형식으로 바꾼다.

이번 범위는 시트1형(첫 열 '기준년도', 나머지 열은 숫자 항목)뿐이다.
연도 열이 하나 더 있거나 비고·설명 열이 있는 시트2형은 '건너뜀'으로 남긴다.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from statpipe.models import KIND_SERIES, KIND_UNSUPPORTED, CollectedFile, TableData
from statpipe.registry import Registry

PERIOD_LABELS = {"기준년도", "기준연도", "연도", "년도", "자료시점", "year", "period"}
TEXT_COLUMN_LABELS = {"비고", "설명", "내용", "주석", "주요내용", "비 고"}


def norm_label(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return re.sub(r"\s+", " ", str(value)).strip()


def parse_value(value: Any, placeholders: list[str]) -> dict[str, Any]:
    """셀 값을 {text, num, kind}로 바꾼다. kind: number / blank / placeholder / text."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return {"text": "", "num": None, "kind": "blank"}
    if isinstance(value, bool):
        return {"text": cell_text(value), "num": None, "kind": "text"}
    if isinstance(value, (int, float)):
        number = float(value)
        return {"text": cell_text(value), "num": number, "kind": "number"}
    text = cell_text(value)
    if text in placeholders:
        return {"text": text, "num": None, "kind": "placeholder"}
    candidate = text.replace(",", "")
    if re.fullmatch(r"[-+]?\d+(\.\d+)?", candidate):
        number = float(candidate)
        normalized = str(int(number)) if number.is_integer() and "." not in candidate else candidate.lstrip("+")
        return {"text": normalized, "num": number, "kind": "number"}
    return {"text": text, "num": None, "kind": "text"}


def sheet_matrix(worksheet) -> list[tuple[int, list[Any]]]:
    """(엑셀 행 번호, 값 목록)으로 읽고 앞뒤의 빈 행·빈 열을 지운다."""
    rows: list[tuple[int, list[Any]]] = []
    for row_no, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
        values = list(row)
        if any(cell_text(v) for v in values):
            rows.append((row_no, values))
    if not rows:
        return []
    width = max(
        (max((i for i, v in enumerate(values) if cell_text(v)), default=-1) + 1 for _, values in rows),
        default=0,
    )
    return [(row_no, (values + [None] * width)[:width]) for row_no, values in rows]


def classify(header: list[str]) -> str:
    """시트1형이면 빈 문자열, 아니면 건너뛰는 이유를 돌려준다."""
    if not header or norm_label(header[0]) not in PERIOD_LABELS:
        return "첫 열 머리글이 '기준년도'가 아닙니다"
    others = [norm_label(h) for h in header[1:]]
    if not others:
        return "기준년도 외에 항목 열이 없습니다"
    if any(h in PERIOD_LABELS for h in others):
        return "기준년도 외에 연도 열이 더 있습니다(시트2형: 연혁·설명문 표)"
    if any(h in {norm_label(t) for t in TEXT_COLUMN_LABELS} for h in others):
        return "비고·설명 열이 있습니다(시트2형: 연혁·설명문 표)"
    return ""


def period_text(value: Any) -> str:
    text = cell_text(value)
    return text[:-2] if re.fullmatch(r"\d{4}\.0", text) else text


def transform_file(collected: CollectedFile, registry: Registry, placeholders: list[str]) -> list[TableData]:
    tables: list[TableData] = []
    workbook = load_workbook(Path(collected.work_path), data_only=True, read_only=False)
    try:
        for worksheet in workbook.worksheets:
            matrix = sheet_matrix(worksheet)
            entry = registry.find(worksheet.title)
            base = dict(
                file_name=collected.file_name,
                file_hash=collected.file_hash,
                sheet_name=worksheet.title,
                yearbook_code=entry.yearbook_code if entry else "",
                title=(entry.title if entry and entry.title else worksheet.title),
            )
            if not matrix:
                tables.append(TableData(kind=KIND_UNSUPPORTED, note="빈 시트입니다", **base))
                continue
            header_row_no, header_values = matrix[0]
            header = [cell_text(v) for v in header_values]
            reason = classify(header)
            if reason:
                tables.append(TableData(kind=KIND_UNSUPPORTED, note=reason, **base))
                continue
            columns = header[1:]
            rows = []
            for row_no, values in matrix[1:]:
                rows.append(
                    {
                        "period": period_text(values[0]),
                        "row_no": row_no,
                        "values": {
                            column: parse_value(values[index + 1], placeholders)
                            for index, column in enumerate(columns)
                        },
                    }
                )
            tables.append(
                TableData(
                    kind=KIND_SERIES,
                    columns=columns,
                    rows=rows,
                    note=f"머리글 {header_row_no}행",
                    **base,
                )
            )
    finally:
        workbook.close()
    return tables
