"""한글 원고(.hwpx)를 정기 실행(변환 단계)이 다루는 표(TableData)로 바꾸고, 연결표를 채운다.

  연도형(첫 열이 모두 네 자리 연도)  기준년도 = 그 연도, 항목 = 머리 이름('실장급 > 보조')
  그 밖(항목별·연혁 표)              기준년도 = 원고 기준일 연도 한 줄, 항목 = '행 이름 · 열 이름'
비고처럼 글로 된 열은 숫자 검사(R04)를 하지 않는다(kind 'note').

원고를 받으면 연결표(config/registry.csv)에 표 번호·제목·단위·기준일·출처·담당자를 넣거나 고친다.
담당자 메일은 담당자 명단(config/owners.csv)에서 찾는다. 연결표에 이미 실제 주소가 있으면 그대로 둔다.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from statpipe import owners as owners_mod
from statpipe.hwpx import HwpStatistic, HwpTable
from statpipe.models import KIND_SERIES, KIND_UNSUPPORTED, CollectedFile, TableData
from statpipe.registry import Registry, RegistryEntry
from statpipe.transform import TEXT_COLUMN_LABELS, parse_value

_registry_lock = threading.Lock()
YEAR_RE = re.compile(r"^\d{4}$")


def _level_text(paras: list[str]) -> str:
    return re.sub(r"\s{2,}", " ", "".join(p.replace(" ", "") for p in paras)).strip()


def column_label(table: HwpTable, index: int) -> str:
    levels = [_level_text(level) for level in table.column_names(index)]
    out: list[str] = []
    for level in levels:
        if level and (not out or out[-1] != level):
            out.append(level)
    return " > ".join(out) or f"{index + 1}열"


def _is_text_column(table: HwpTable, index: int, placeholders: list[str]) -> bool:
    label = re.sub(r"\s+", "", column_label(table, index).split(" > ")[-1])
    if label in {re.sub(r"\s+", "", x) for x in TEXT_COLUMN_LABELS}:
        return True
    kinds = [parse_value(row[index].text(), placeholders)["kind"] for row in table.rows if index < len(row)]
    filled = [k for k in kinds if k != "blank"]
    return bool(filled) and sum(k == "text" for k in filled) > len(filled) / 2


def _is_year_table(table: HwpTable) -> bool:
    firsts = [re.sub(r"\D", "", r[0].text()) if r else "" for r in table.rows]
    return bool(firsts) and all(YEAR_RE.match(f) and len(r[0].text().strip()) <= 6 for f, r in zip(firsts, table.rows))


def pick_table(stat: HwpStatistic) -> HwpTable | None:
    """값이 있는 표 중 하나: 연도형이면 가장 최근 연도까지 있는 표, 아니면 행이 가장 많은 표."""
    tables = [t for t in stat.tables if t.rows]
    if not tables:
        return None
    def score(t: HwpTable):
        years = [int(re.sub(r"\D", "", r[0].text())[:4]) for r in t.rows if _is_year_table(t)] or [0]
        return (max(years), len(t.rows))
    return max(tables, key=score)


def to_tables(collected: CollectedFile, stats: list[HwpStatistic], registry: Registry, placeholders: list[str],
              default_year: int) -> list[TableData]:
    tables: list[TableData] = []
    for stat in stats:
        entry = registry.by_code(stat.code)
        sheet = entry.sheet_name if entry else (stat.title or stat.code)
        base = dict(file_name=collected.file_name, file_hash=collected.file_hash, sheet_name=sheet,
                    yearbook_code=entry.yearbook_code if entry else "", title=stat.title or stat.code)
        table = pick_table(stat)
        if table is None:
            tables.append(TableData(kind=KIND_UNSUPPORTED, note="원고에 값 표가 없습니다(그림 등)", **base))
            continue
        text_cols = {j for j in range(1, table.width) if _is_text_column(table, j, placeholders)}
        if _is_year_table(table):
            columns = [column_label(table, j) for j in range(1, table.width)]
            rows = []
            for i, hwp_row in enumerate(table.rows, start=1):
                values = {}
                for j in range(1, table.width):
                    values[columns[j - 1]] = _cell(hwp_row[j].text("\n" if j in text_cols else " "), placeholders, j in text_cols)
                rows.append({"period": re.sub(r"\D", "", hwp_row[0].text())[:4], "row_no": i, "values": values})
        else:
            year = str(stat.target_year or default_year)
            values: dict[str, Any] = {}
            columns = []
            for i, hwp_row in enumerate(table.rows, start=1):
                label = hwp_row[0].text() or f"{i}행"
                for j in range(1, table.width):
                    name = f"{label} · {column_label(table, j)}"
                    if name in values:
                        name = f"{name} ({i})"
                    columns.append(name)
                    values[name] = _cell(hwp_row[j].text("\n" if j in text_cols else " "), placeholders, j in text_cols)
            rows = [{"period": year, "row_no": 1, "values": values}]
        tables.append(TableData(kind=KIND_SERIES, columns=columns, rows=rows,
                                note=f"한글 원고 ({'연도형' if _is_year_table(table) else '항목형'})", **base))
    return tables


def _cell(text: str, placeholders: list[str], is_note: bool) -> dict[str, Any]:
    if is_note:
        return {"text": text, "num": None, "kind": "note" if text else "blank"}
    return parse_value(text, placeholders)


def sync_registry(registry_path: Path, stats: list[HwpStatistic]) -> Registry:
    """원고의 통계를 연결표에 넣거나 고친다. 담당자 메일은 명단에서(없으면 가상 주소로 명단에 추가)."""
    with _registry_lock:
        owner_rows = owners_mod.ensure(owners_mod.path_for(registry_path),
                                       [(s.officer, s.department, s.position, s.phone) for s in stats if s.officer])
        registry = Registry.load(registry_path)
        entries = list(registry.entries)
        changed = False
        for stat in stats:
            if not any(t.rows for t in stat.tables):
                continue
            owner = owners_mod.find(owner_rows, stat.officer, stat.department) if stat.officer else None
            fields = {
                "title": stat.title,
                "unit": stat.unit,
                "base_date": stat.base_date,
                "source": stat.source,
                "owner_name": " ".join(x for x in [stat.department, stat.position, stat.officer] if x),
                "owner_phone": stat.phone,
            }
            if owner:
                fields["owner_email"] = owner["메일"]
            entry = next((e for e in entries if e.yearbook_code == stat.code), None)
            if entry is None:
                sheet = stat.title or stat.code
                if any(e.sheet_name == sheet for e in entries):
                    sheet = f"{stat.code} {sheet}"
                entries.append(RegistryEntry(sheet_name=sheet, yearbook_code=stat.code, **{k: v for k, v in fields.items() if v}))
                changed = True
                continue
            if entry.owner_email and not owners_mod.is_fake(entry.owner_email, owners_mod.FAKE_DOMAINS):
                fields.pop("owner_email", None)   # 직접 넣어 둔 실제 주소는 그대로 둔다
            for key, value in fields.items():
                if value and getattr(entry, key) != value:
                    setattr(entry, key, value)
                    changed = True
        if changed:
            entries.sort(key=lambda e: [int(p) if p.isdigit() else 0 for p in re.split(r"[-.]", e.yearbook_code)])
            registry = Registry(entries)
            registry_path.parent.mkdir(parents=True, exist_ok=True)
            registry.save(registry_path)
        return registry
