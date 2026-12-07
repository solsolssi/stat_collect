"""통합개방관리시스템 업로드 파일 만들기: 내려받은 시스템 파일 + 한글 원고 → 올해 행을 덧붙인 파일.

시스템 파일(통계마다 .xls/.xlsx 하나)은 과거 연도를 모두 갖고 있고, 원고(.hwpx)는 올해 값을 갖고 있다.
통계 이름으로 둘을 짝지은 뒤 통계 모양에 따라 올해 행을 만든다.

  연도형  첫 열 기준년도 = 원고의 연도 열         (정부조직 변천)    → 원고의 올해 행 1개
  항목형  기준년도 + 항목(유형·기관…) + 값         (부속기관)         → 원고의 모든 행에 올해 기준년도
  연혁형  기준년도 + 년도(일자) + 값 + 비고        (정부조직 변천 내용) → 시스템에 없는 년도 행만 올해 기준년도로

열은 머리 이름으로 맞춘다(위 칸 이름까지 비교). 원고에 없는 '소계'는 같은 묶음의 열을 더해 넣고,
그 밖에 원고에 없는 열은 0으로 채운 뒤 검토 사항에 남긴다. 이미 올해 행이 있으면 바꿔 쓴다(다시 만들어도 안전).
"""

from __future__ import annotations

import difflib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from statpipe.hwpx import Cell, HwpStatistic, HwpTable

YEAR_COL = "기준년도"
SUBTOTAL_NAMES = {"소계", "합계", "계"}
PLACEHOLDER_ZERO = {"-", "–", "－", "−"}
DATE_KEY_RE = re.compile(r"^\d{4}(\.\d{1,2}(\.\d{1,2})?\.?)?$")


def norm(text: Any) -> str:
    value = re.sub(r"[^가-힣A-Za-z0-9]", "", str(text or ""))
    return value.replace("년도", "연도")


# ---- 시스템 파일 -----------------------------------------------------------------
@dataclass
class SystemFile:
    file_name: str
    sheet_name: str
    header: list[list[str]]               # 머리 줄(1~2줄)
    rows: list[list[Any]]                 # 값 줄 (파일 그대로의 값: 글자/숫자)
    year_col: int
    no_col: int | None

    @property
    def stem(self) -> str:
        return Path(self.file_name).stem

    @property
    def leaf(self) -> list[str]:
        return self.header[-1]

    def standalone(self, col: int) -> bool:
        """머리가 위아래로 합쳐진 단독 열(예: '기준년도', '독립형'). 위 칸이 옆 열과 이어지면 묶음의 일부다."""
        if len(self.header) < 2:
            return True
        top = self.header[0]
        if norm(top[col]) != norm(self.leaf[col]):
            return False
        neighbours = [c for c in (col - 1, col + 1) if 0 <= c < len(top)]
        return not any(top[c] == top[col] for c in neighbours)

    def parent(self, col: int) -> str:
        if len(self.header) < 2 or self.standalone(col):
            return ""
        return self.header[0][col]

    def value_cols(self) -> list[int]:
        return [c for c in range(len(self.leaf)) if c not in (self.year_col, self.no_col)]

    def is_numeric_col(self, col: int) -> bool | None:
        values = [r[col] for r in self.rows if col < len(r) and r[col] not in (None, "")]
        if not values:
            return None
        return sum(isinstance(v, (int, float)) for v in values) >= len(values) / 2


def _clean(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def read_system_file(name: str, data: bytes) -> SystemFile:
    suffix = Path(name).suffix.lower()
    if suffix == ".xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=data)
        sheet = book.sheet_by_index(0)
        matrix = []
        for r in range(sheet.nrows):
            row = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                row.append(_clean(cell.value) if cell.ctype in (1, 2) else None)
            matrix.append(row)
        sheet_name = sheet.name
    elif suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), data_only=True)
        ws = wb.worksheets[0]
        matrix = [[_clean(v) for v in row] for row in ws.iter_rows(values_only=True)]
        # openpyxl은 병합 칸의 나머지를 비워 두므로 왼쪽/위 값으로 채운다(머리 줄만)
        for rng in ws.merged_cells.ranges:
            top = matrix[rng.min_row - 1][rng.min_col - 1]
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    if r <= 3:
                        matrix[r - 1][c - 1] = top
        sheet_name = ws.title
    else:
        raise ValueError(f"{name}: 시스템 파일은 .xls 또는 .xlsx여야 합니다.")
    matrix = [row for row in matrix if any(v not in (None, "") for v in row)]
    if not matrix:
        raise ValueError(f"{name}: 빈 파일입니다.")
    first = [str(v or "").strip() for v in matrix[0]]
    if YEAR_COL not in first:
        raise ValueError(f"{name}: 첫 줄에 '기준년도' 열이 없습니다(통합개방관리시스템 일괄등록 양식인지 확인).")
    year_col = first.index(YEAR_COL)
    no_col = first.index("No") if "No" in first else None
    count = 0
    while count < len(matrix) and str(matrix[count][year_col] or "").strip() == YEAR_COL:
        count += 1
    header = [[str(v or "").strip() for v in row] for row in matrix[:count]]
    width = len(header[0])
    rows = [list(row[:width]) + [None] * (width - len(row)) for row in matrix[count:]]
    for row in rows:
        if row[year_col] is not None:
            row[year_col] = str(row[year_col]).strip()
    return SystemFile(name, sheet_name, header, rows, year_col, no_col)


# ---- 짝짓기 ---------------------------------------------------------------------
def match_files(stats: list[HwpStatistic], files: list[SystemFile]) -> dict[str, SystemFile]:
    """통계 표번호 → 시스템 파일. 이름(파일·시트)이 같으면 짝, 아니면 한쪽이 다른 쪽을 포함하는 유일한 것."""
    result: dict[str, SystemFile] = {}
    used: set[int] = set()
    keyed = [(f, {norm(f.stem), norm(f.sheet_name)}) for f in files]
    for stat in stats:
        title = norm(stat.title)
        if not title:
            continue
        exact = [f for f, keys in keyed if title in keys and id(f) not in used]
        if len(exact) == 1:
            result[stat.code] = exact[0]
            used.add(id(exact[0]))
    for stat in stats:
        if stat.code in result or not norm(stat.title):
            continue
        title = norm(stat.title)
        near = [f for f, keys in keyed if id(f) not in used and any(title in k or (k and k in title) for k in keys)]
        if len(near) == 1:
            result[stat.code] = near[0]
            used.add(id(near[0]))
    return result


# ---- 열 맞추기 -------------------------------------------------------------------
@dataclass
class HwpColumn:
    index: int
    leaf: set[str]
    parents: list[str]
    label: str


def _hwp_columns(table: HwpTable) -> list[HwpColumn]:
    columns = []
    for j in range(table.width):
        names = table.column_names(j)
        if not names:
            columns.append(HwpColumn(j, set(), [], ""))
            continue
        leaf_paras = names[-1]
        leaf = {norm(p) for p in leaf_paras} | {norm("".join(leaf_paras))}
        if j == 0:   # 왼쪽 위 칸('구분/연도')은 모든 이름이 후보
            leaf |= {norm(p) for level in names for p in level}
        parents = [norm("".join(level)) for level in names[:-1]]
        columns.append(HwpColumn(j, {x for x in leaf if x}, parents, " ".join(leaf_paras)))
    return columns


@dataclass
class ColumnPlan:
    mapping: dict[int, int] = field(default_factory=dict)     # 시스템 열 → 원고 열
    subtotal: dict[int, list[int]] = field(default_factory=dict)   # 시스템 소계 열 → 더할 시스템 열
    zero: list[int] = field(default_factory=list)              # 원고에 없어서 0으로 채우는 열
    by_position: list[int] = field(default_factory=list)       # 이름이 달라 위치로 맞춘 시스템 열
    unused_hwp: list[int] = field(default_factory=list)


def plan_columns(system: SystemFile, table: HwpTable, *, key_col: int | None) -> ColumnPlan:
    plan = ColumnPlan()
    hwp = _hwp_columns(table)
    cols = system.value_cols() if key_col is None else [c for c in system.value_cols() if c != key_col]
    if key_col is not None:
        plan.mapping[key_col] = 0
    for c in cols:
        leaf, parent = norm(system.leaf[c]), norm(system.parent(c))
        found = [h for h in hwp if leaf in h.leaf]
        if len(found) > 1 and parent:
            found = [h for h in found if parent in h.parents]
        if len(found) > 1:
            found = [h for h in found if h.index not in plan.mapping.values()]
        if len(found) == 1:
            plan.mapping[c] = found[0].index
    # 소계: 같은 위 칸(묶음)의 다른 열 합
    for c in cols:
        if c in plan.mapping or norm(system.leaf[c]) not in SUBTOTAL_NAMES or not system.parent(c):
            continue
        siblings = [o for o in cols if o != c and system.parent(o) == system.parent(c)]
        if siblings:
            plan.subtotal[c] = siblings
    # 이름이 다른 열: 앞뒤로 맞춘 열 사이의 빈자리 수가 같으면 순서대로 맞춘다
    pending = [c for c in cols if c not in plan.mapping and c not in plan.subtotal]
    anchors = sorted((c, h) for c, h in plan.mapping.items())
    for c in pending:
        before = max((a for a in anchors if a[0] < c), default=(None, -1))
        after = min((a for a in anchors if a[0] > c), default=(None, table.width))
        run = [x for x in pending if (before[0] is None or x > before[0]) and (after[0] is None or x < after[0])]
        gap = [j for j in range(before[1] + 1, after[1]) if j not in plan.mapping.values()]
        if len(run) == len(gap) and gap:
            for x, j in zip(run, gap):
                if x not in plan.mapping:
                    plan.mapping[x] = j
                    plan.by_position.append(x)
    plan.zero = [c for c in cols if c not in plan.mapping and c not in plan.subtotal]
    plan.unused_hwp = [j for j in range(table.width) if j not in plan.mapping.values()]
    return plan


# ---- 값 바꾸기 -------------------------------------------------------------------
def to_number(text: str) -> tuple[Any, bool]:
    value = text.replace(",", "").replace(" ", "").replace("△", "-").replace("▲", "")
    if value in PLACEHOLDER_ZERO:
        return 0, True
    if value == "":
        return None, True
    try:
        number = float(value.rstrip("%"))
    except ValueError:
        return text, False
    return (int(number) if number.is_integer() else number), True


@dataclass
class Result:
    code: str
    title: str
    file_name: str = ""
    kind: str = ""
    status: str = ""          # 만듦 / 시스템 파일 없음 / 표 없음 / 원고에 없음
    added: int = 0
    replaced: int = 0
    warnings: list[str] = field(default_factory=list)
    memos: list[str] = field(default_factory=list)
    output: bytes | None = None
    target_year: int | None = None


def _kind(system: SystemFile, table: HwpTable) -> tuple[str, int | None]:
    names = [norm(x) for x in system.leaf]
    if "연도" in names:
        return "연혁형", names.index("연도")
    first = [r[0].text() for r in table.rows if r]
    if first and all(re.fullmatch(r"\d{4}", norm(x)) for x in first):
        return "연도형", None
    return "항목형", None


def _best_table(system: SystemFile, stat: HwpStatistic) -> tuple[HwpTable, ColumnPlan, str, int | None]:
    best = None
    for table in stat.tables:
        if not table.rows:
            continue
        kind, key_col = _kind(system, table)
        plan = plan_columns(system, table, key_col=key_col)
        score = len(plan.mapping) - len(plan.by_position) * 0.5 - len(plan.zero)
        if kind == "연도형":
            score += 1
        if best is None or score > best[0] or (score == best[0] and _max_year(table) > _max_year(best[1])):
            best = (score, table, plan, kind, key_col)
    if best is None:
        raise ValueError("원고에 값이 있는 표가 없습니다.")
    return best[1], best[2], best[3], best[4]


def _max_year(table: HwpTable) -> int:
    years = [int(m.group(0)) for r in table.rows if r for m in [re.match(r"\d{4}", norm(r[0].text()))] if m]
    return max(years, default=0)


def build_one(system: SystemFile, stat: HwpStatistic, *, target_year: int | None = None) -> Result:
    result = Result(stat.code, stat.title, file_name=f"{system.stem}.xlsx", memos=list(stat.memos))
    table, plan, kind, key_col = _best_table(system, stat)
    result.kind = kind
    year = target_year or stat.target_year or _max_year(table)
    if not year:
        raise ValueError("기준 연도를 알 수 없습니다(원고에 '(2025. 12. 31. 기준)' 같은 줄이 없음).")
    result.target_year = year
    year_text = str(year)
    others = [t for t in stat.tables if t is not table and t.rows]
    if others:
        result.warnings.append(f"원고에 모양이 다른 표가 {len(others)}개 더 있어 시스템 양식과 맞는 표만 썼습니다.")
    for c in plan.by_position:
        result.warnings.append(f"열 이름이 달라 위치로 맞춤: 시스템 '{system.leaf[c]}' ← 원고 '{_hwp_label(table, plan.mapping[c])}'")
    for c in plan.zero:
        result.warnings.append(f"원고에 없는 열 '{_col_label(system, c)}'은 0으로 채웠습니다.")
    for j in plan.unused_hwp:
        if j == 0 and kind == "연도형":
            continue
        result.warnings.append(f"시스템 양식에 없는 원고 열 '{_hwp_label(table, j)}'은 넣지 않았습니다.")

    numeric = {c: system.is_numeric_col(c) for c in range(len(system.leaf))}

    def convert(c: int, cell: Cell, where: str) -> Any:
        joiner = "\n" if norm(system.leaf[c]) == "비고" else " "
        text = cell.text(joiner)
        hwp_numeric = bool(re.fullmatch(r"[△▲\-−–－]?[\d, ]+(\.\d+)?%?|[-–－−]", text.replace(" ", ""))) if text else False
        if numeric.get(c) or (numeric.get(c) is None and hwp_numeric):
            value, ok = to_number(text)
            if not ok:
                result.warnings.append(f"{where} '{system.leaf[c]}' 값 '{text}'을 숫자로 읽지 못해 글자로 넣었습니다.")
            return value
        return text

    def make_row(hwp_row: list[Cell], where: str) -> list[Any]:
        row: list[Any] = [None] * len(system.leaf)
        row[system.year_col] = year_text
        for c, j in plan.mapping.items():
            if j < len(hwp_row):
                row[c] = convert(c, hwp_row[j], where)
        for c, siblings in plan.subtotal.items():
            row[c] = sum(v for v in (row[s] for s in siblings) if isinstance(v, (int, float)))
        for c in plan.zero:
            row[c] = 0 if numeric.get(c) is not False else ""
        return row

    kept = [r for r in system.rows if str(r[system.year_col] or "") != year_text]
    result.replaced = len(system.rows) - len(kept)
    new_rows: list[list[Any]] = []

    if kind == "연도형":
        targets = [r for r in table.rows if norm(r[0].text()) == year_text]
        if not targets:
            raise ValueError(f"원고 표에 {year}년 행이 없습니다.")
        new_rows = [make_row(targets[0], f"{year}년")]
        _compare_past_years(system, table, plan, make_row, year_text, result)
    elif kind == "연혁형":
        existing = {norm(r[key_col]) for r in kept if r[key_col] not in (None, "")}
        for hwp_row in table.rows:
            key = hwp_row[0].text()
            if norm(key) and norm(key) not in existing:
                row = make_row(hwp_row, key)
                row[key_col] = key
                new_rows.append(row)
        if not new_rows:
            result.warnings.append("시스템 파일에 없는 새 년도(일자) 행이 원고에 없습니다. 바뀐 것이 없으면 올리지 않아도 됩니다.")
    else:
        label_col = next((c for c, j in sorted(plan.mapping.items(), key=lambda x: x[1]) if j == 0), None)
        previous_labels = _labels(system, kept, label_col)
        for hwp_row in table.rows:
            row = make_row(hwp_row, hwp_row[0].text() or "항목")
            if label_col is not None:
                row[label_col] = _match_label(row[label_col], previous_labels, result)
            new_rows.append(row)
        if label_col is not None and previous_labels:
            now = {norm(r[label_col]) for r in new_rows}
            missing = [label for label in previous_labels if norm(label) not in now]
            if missing:
                result.warnings.append("작년에 있던 항목이 원고에 없습니다: " + ", ".join(missing))
    if system.no_col is not None:
        start = max((r[system.no_col] for r in kept if isinstance(r[system.no_col], (int, float))), default=0)
        for i, row in enumerate(new_rows, start=1):
            row[system.no_col] = int(start) + i
    result.added = len(new_rows)
    result.output = write_xlsx(system, kept + new_rows)
    result.status = "만듦"
    return result


def _labels(system: SystemFile, rows: list[list[Any]], label_col: int | None) -> list[str]:
    if label_col is None or not rows:
        return []
    last_year = max(str(r[system.year_col]) for r in rows)
    labels = []
    for r in rows:
        if str(r[system.year_col]) == last_year and r[label_col] not in (None, "") and r[label_col] not in labels:
            labels.append(str(r[label_col]))
    return labels


def _match_label(label: Any, previous: list[str], result: Result) -> Any:
    if not previous or label in (None, ""):
        return label
    by_norm = {norm(p): p for p in previous}
    if norm(label) in by_norm:
        return by_norm[norm(label)]
    # 원고 이름이 시스템 이름의 줄임말이면(글자가 순서대로 모두 들어 있음, 예: 기타기관 ⊂ 기타행정기관) 시스템 이름으로
    short = [p for p in previous if _is_subsequence(norm(label), norm(p))]
    if len(short) == 1:
        result.warnings.append(f"항목 이름을 시스템에 맞춤: 원고 '{label}' → 시스템 '{short[0]}'")
        return short[0]
    scores = sorted(((difflib.SequenceMatcher(None, norm(label), norm(p)).ratio(), p) for p in previous), reverse=True)
    hint = f" (작년 '{scores[0][1]}'과 비슷 — 오타면 원고나 시스템 이름을 고치세요)" if scores and scores[0][0] >= 0.6 else ""
    result.warnings.append(f"작년에 없던 새 항목: '{label}'{hint}")
    return label


def _is_subsequence(short: str, long: str) -> bool:
    if not short or len(short) >= len(long):
        return False
    it = iter(long)
    return all(ch in it for ch in short)


def _compare_past_years(system, table, plan, make_row, year_text, result) -> None:
    by_year = {str(r[system.year_col]): r for r in system.rows}
    changed = []
    for hwp_row in table.rows:
        year = norm(hwp_row[0].text())
        if year == year_text or year not in by_year:
            continue
        mine = make_row(hwp_row, f"{year}년")
        theirs = by_year[year]
        for c in plan.mapping:
            if c == system.year_col:
                continue
            a, b = mine[c], theirs[c]
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                if abs(a - b) > 1e-9:
                    changed.append(f"{year}년 {system.leaf[c]}: 시스템 {b} → 원고 {a}")
            elif norm(a) != norm(b):
                changed.append(f"{year}년 {system.leaf[c]}: 시스템 '{b}' → 원고 '{a}'")
    if changed:
        result.warnings.append(f"과거 연도 값이 시스템과 다릅니다({len(changed)}칸, 올리는 파일은 시스템 값 유지): "
                               + "; ".join(changed[:5]) + (" …" if len(changed) > 5 else ""))


def _hwp_label(table: HwpTable, j: int) -> str:
    names = table.column_names(j)
    return " > ".join(" ".join(level) for level in names) if names else f"{j + 1}번째 열"


def _col_label(system: SystemFile, c: int) -> str:
    parent = system.parent(c)
    return f"{parent} > {system.leaf[c]}" if parent else system.leaf[c]


# ---- 엑셀 쓰기 -------------------------------------------------------------------
def write_xlsx(system: SystemFile, rows: list[list[Any]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = system.sheet_name[:31]
    for header in system.header:
        ws.append(header)
    width = len(system.leaf)
    if len(system.header) > 1:
        top = system.header[0]
        vertical = {c for c in range(width) if system.standalone(c)}
        for c in vertical:
            ws.merge_cells(start_row=1, end_row=len(system.header), start_column=c + 1, end_column=c + 1)
        c = 0
        while c < width:
            end = c
            while end + 1 < width and top[end + 1] == top[c] and end + 1 not in vertical and c not in vertical:
                end += 1
            if end > c:
                ws.merge_cells(start_row=1, end_row=1, start_column=c + 1, end_column=end + 1)
            c = end + 1
    for r in range(1, len(system.header) + 1):
        for cell in ws[r]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in rows:
        ws.append([None if v == "" else v for v in row])
    for c in range(width):
        ws.column_dimensions[get_column_letter(c + 1)].width = 12 if c == system.year_col else 16
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# ---- 묶음 -----------------------------------------------------------------------
def read_system_files(uploads: list[tuple[str, bytes]]) -> tuple[list[SystemFile], list[str]]:
    """올린 파일들(.xls/.xlsx/.zip) → 시스템 파일 목록, 읽지 못한 파일 사유."""
    files, problems = [], []
    for name, data in uploads:
        if name.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    inner = _zip_name(info)
                    if Path(inner).suffix.lower() in (".xls", ".xlsx") and not Path(inner).name.startswith(("~$", "._")):
                        _read_into(Path(inner).name, zf.read(info), files, problems)
        elif Path(name).suffix.lower() in (".xls", ".xlsx"):
            _read_into(name, data, files, problems)
    return files, problems


def _zip_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("cp949")   # 윈도우에서 만든 zip의 한글 이름
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _read_into(name: str, data: bytes, files: list, problems: list) -> None:
    try:
        files.append(read_system_file(name, data))
    except Exception as error:   # 한 파일이 이상해도 나머지는 만든다
        problems.append(f"{name}: {error}")


def build_package(stats: list[HwpStatistic], system_files: list[SystemFile], *, target_year: int | None = None,
                  problems: list[str] | None = None) -> tuple[bytes, list[Result]]:
    matched = match_files(stats, system_files)
    results: list[Result] = []
    for stat in stats:
        system = matched.get(stat.code)
        if not stat.tables or not any(t.rows for t in stat.tables):
            results.append(Result(stat.code, stat.title, status="표 없음(그림 등)", memos=list(stat.memos)))
            continue
        if system is None:
            results.append(Result(stat.code, stat.title, status="시스템 파일 없음", memos=list(stat.memos),
                                  warnings=["같은 이름의 시스템 파일을 올려 주세요(통합개방관리시스템에서 내려받은 파일)."]))
            continue
        try:
            results.append(build_one(system, stat, target_year=target_year))
        except ValueError as error:
            results.append(Result(stat.code, stat.title, file_name=system.file_name, status="만들지 못함",
                                  warnings=[str(error)], memos=list(stat.memos)))
    used = {id(f) for f in matched.values()}
    for f in system_files:
        if id(f) not in used:
            results.append(Result("", f.stem, file_name=f.file_name, status="원고에 없음",
                                  warnings=["이 시스템 파일과 이름이 같은 통계가 원고에 없습니다."]))
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for r in results:
            if r.output:
                zf.writestr(r.file_name, r.output)
        zf.writestr("00_업로드_순서표.xlsx", order_workbook(results, problems or []))
    return archive.getvalue(), results


def order_workbook(results: list[Result], problems: list[str]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "업로드 순서표"
    made = [r for r in results if r.output]
    ws.append([f"통합개방관리시스템 일괄등록 순서표 · {datetime.now():%Y-%m-%d %H:%M} · 만든 파일 {len(made)}개"])
    ws.append(["사이트에서 통계를 하나씩 열어 같은 이름의 파일을 올리고 '업로드 완료'에 O를 적으세요. 검토 사항이 있으면 먼저 확인하세요."])
    headers = ["순서", "표 번호", "통계명", "올릴 파일", "모양", "기준년도", "추가한 행", "바꾼 행", "검토 사항", "원고 메모", "업로드 완료"]
    ws.append(headers)
    head_row = ws.max_row
    for i, r in enumerate(made, start=1):
        ws.append([i, r.code, r.title, r.file_name, r.kind, r.target_year, r.added, r.replaced,
                   "\n".join(r.warnings), "\n".join(r.memos), ""])
    fill = PatternFill("solid", fgColor="EEF2F7")
    for cell in ws[head_row]:
        cell.font = Font(bold=True)
        cell.fill = fill
    for row in ws.iter_rows(min_row=head_row + 1):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for letter, width in zip("ABCDEFGHIJK", [6, 10, 30, 36, 8, 9, 9, 8, 60, 40, 11]):
        ws.column_dimensions[letter].width = width
    ws["A1"].font = Font(bold=True, size=12)
    ws.freeze_panes = ws.cell(head_row + 1, 1)

    other = wb.create_sheet("만들지 못한 것")
    other.append(["표 번호", "통계명", "상태", "사유"])
    for r in results:
        if not r.output:
            other.append([r.code, r.title, r.status, "\n".join(r.warnings)])
    for p in problems:
        other.append(["", "", "읽지 못한 파일", p])
    for letter, width in zip("ABCD", [10, 34, 18, 80]):
        other.column_dimensions[letter].width = width
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
