"""한글(.hwpx) 연보 원고 읽기.

연보 원고 한 파일(장 전체든 담당자 한 페이지든)에서 통계마다 다음을 뽑는다.
  표 번호·국문/영문 제목      제목 상자(2행 1열 표)의 '1-1-1-2 정부조직 변천 Evolution of …'
  기준일·단위                표 첫 줄 '(2025. 12. 31. 기준) … (단위: 개)'
  주석                       표 아래 '주)', '#주1)', '- …' 문단
  담당 부서·직급·이름·전화·출처 '* 조직기획과 주무관 김일표 (044-205-2315) / 정부조직관리정보시스템(…)'
  메모                       원고에 달린 검토 메모(값에서는 빼고 따로 모은다)
  표                         머리(여러 줄·병합)와 값. 페이지가 넘어가 나뉜 표는 머리가 같으면 이어 붙인다.

한 칸 안의 국문·영문은 문단으로 나뉘어 있어서, 국문 문단만 값으로 쓴다.
"""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

HANGUL = re.compile(r"[가-힣]")
LATIN = re.compile(r"[A-Za-z]")
CODE_RE = re.compile(r"^\s*(\d+-\d+-\d+(?:-\d+)?)")
BASE_DATE_RE = re.compile(r"\(\s*(\d{4})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?\s*기준\s*\)")
BASE_YEAR_RE = re.compile(r"\(\s*(\d{4})\s*(?:년)?\s*(?:말|기준)")
UNIT_RE = re.compile(r"\(\s*단위\s*:\s*([^)]*)\)")
CONTACT_RE = re.compile(r"^\*\s*(\S+)\s+(\S+)\s+(\S+)\s*\(([\d\-\s)(~]+?)\)\s*(?:/\s*(.*))?$")
NOTE_RE = re.compile(r"^(#?\s*주\s*\d*\s*\)|-\s|※|Note)")
HEADER_WORDS = ("구분", "연도", "년도", "기관명", "유형", "항목", "Year", "Classification")
NUMERIC_RE = re.compile(r"^[△▲\-−]?[\d,]+(\.\d+)?%?$")
PLACEHOLDERS = {"-", "–", "－", "…", "x", "X", "ㆍ"}
SKIP_TAGS = {"tbl", "fieldBegin", "linesegarray", "pic", "rect", "ellipse", "container", "equation", "line", "arc", "polygon", "curve"}


def korean_part(para: str) -> str:
    """'해양안전심판원 Korea Maritime …' → '해양안전심판원'. 한글이 없고 영단어가 있으면 버린다."""
    para = para.strip()
    if not re.search(r"[A-Za-z]{3,}", para):
        return para
    if not HANGUL.search(para):
        return ""
    last = max(m.end() for m in HANGUL.finditer(para))
    tail = para[last:]
    cut = re.search(r"[A-Za-z]{3,}", tail)
    if not cut:
        return para
    head = para[: last + cut.start()]
    # 영문 앞에 따라 붙은 여는 괄호·공백은 버리고, 닫힌 괄호까지만 남긴다
    head = re.sub(r"[\s(（\[]+$", "", head)
    return head.strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class HwpxError(ValueError):
    pass


# ---- 낮은 단계: 문단·칸 ---------------------------------------------------------
def _para_text(p: ET.Element) -> str:
    """문단의 글자. 표·그림·메모(fieldBegin 안의 subList)는 빼고, 탭은 공백으로."""
    out: list[str] = []

    def rec(node: ET.Element) -> None:
        for child in node:
            tag = _local(child.tag)
            if tag in SKIP_TAGS:
                continue
            if tag == "t":
                out.append(child.text or "")
                for part in child:
                    name = _local(part.tag)
                    out.append(" " if name in ("tab", "nbSpace") else "\u2028" if name == "lineBreak" else (part.text or ""))
                    out.append(part.tail or "")
            else:
                rec(child)

    rec(p)
    return re.sub(r"[ \t ]+", " ", "".join(out)).strip()


def _memos(p: ET.Element) -> list[str]:
    memos = []
    for fb in p.iter():
        if _local(fb.tag) != "fieldBegin" or fb.get("type") != "MEMO":
            continue
        texts = []
        for sub in fb:
            if _local(sub.tag) == "subList":
                texts += [_para_text(q) for q in sub if _local(q.tag) == "p"]
        memo = " ".join(t for t in texts if t)
        if memo:
            memos.append(memo)
    return memos


def _tables_in(node: ET.Element) -> list[ET.Element]:
    found = []
    for child in node:
        tag = _local(child.tag)
        if tag == "tbl":
            found.append(child)
        elif tag != "fieldBegin":
            found += _tables_in(child)
    return found


@dataclass
class Cell:
    row: int
    col: int
    row_span: int
    col_span: int
    paras: list[str]

    @property
    def korean(self) -> list[str]:
        """국문 문단만(영문만 있는 문단은 빼고, 국문 뒤에 붙은 영문은 잘라낸다). 숫자·기호만 있는 문단은 남긴다."""
        keep = []
        for para in self.paras:
            part = korean_part(para)
            if part:
                keep.append(part)
        return keep

    def text(self, joiner: str = " ") -> str:
        """국문 문단을 잇는다. 다음 문단이 '('로 시작하면 붙여 쓴다('원장 5명' + '(고위공무원)')."""
        out = ""
        for part in self.korean:
            if not out:
                out = part
            elif joiner == " " and part[:1] in "(（":
                out += part
            else:
                out += joiner + part
        # 칸 안 줄바꿈: '(' 앞이면 붙이고, 나머지는 joiner(보통 공백)로
        out = re.sub(" ?\u2028(?=[(（])", "", out).replace("\u2028", joiner)
        return re.sub(r" {2,}", " ", out).strip()

    @property
    def all_text(self) -> str:
        return " / ".join(p.replace("\u2028", " ") for p in self.paras if p)


def _grid(tbl: ET.Element) -> list[list[Cell | None]]:
    rows, cols = int(tbl.get("rowCnt", "0")), int(tbl.get("colCnt", "0"))
    grid: list[list[Cell | None]] = [[None] * cols for _ in range(rows)]
    for tr in tbl:
        if _local(tr.tag) != "tr":
            continue
        for tc in tr:
            if _local(tc.tag) != "tc":
                continue
            attrs = {_local(x.tag): x.attrib for x in tc if _local(x.tag) in ("cellAddr", "cellSpan")}
            r, c = int(attrs["cellAddr"]["rowAddr"]), int(attrs["cellAddr"]["colAddr"])
            span = attrs.get("cellSpan", {})
            rs, cs = int(span.get("rowSpan", 1)), int(span.get("colSpan", 1))
            paras: list[str] = []
            for sub in tc:
                if _local(sub.tag) == "subList":
                    paras = [_para_text(p) for p in sub if _local(p.tag) == "p"]
            cell = Cell(r, c, rs, cs, [p for p in paras if p])
            for i in range(r, min(r + rs, rows)):
                for j in range(c, min(c + cs, cols)):
                    grid[i][j] = cell
    return [row for row in grid if any(row)]


# ---- 통계 단위 ------------------------------------------------------------------
@dataclass
class HwpTable:
    header: list[list[Cell]]          # 머리 줄들(병합 칸은 같은 Cell이 반복)
    rows: list[list[Cell]]            # 값 줄들

    @property
    def width(self) -> int:
        return len(self.rows[0]) if self.rows else (len(self.header[0]) if self.header else 0)

    def column_names(self, index: int) -> list[list[str]]:
        """열 하나의 머리 이름: 위 줄부터 [국문 문단들] 목록(병합으로 같은 칸이면 한 번만)."""
        names: list[list[str]] = []
        seen: list[int] = []
        for row in self.header:
            cell = row[index]
            if id(cell) in seen:
                continue
            seen.append(id(cell))
            names.append(cell.korean)
        return names

    def signature(self) -> tuple:
        return tuple(tuple(tuple(c.korean) for c in row) for row in self.header)


@dataclass
class HwpStatistic:
    code: str
    title: str = ""
    title_en: str = ""
    base_date: str = ""               # '2025-12-31'
    target_year: int | None = None
    unit: str = ""
    department: str = ""
    position: str = ""
    officer: str = ""
    phone: str = ""
    source: str = ""
    notes: list[str] = field(default_factory=list)
    memos: list[str] = field(default_factory=list)
    tables: list[HwpTable] = field(default_factory=list)
    meta_line: str = ""

    def to_summary(self) -> dict[str, Any]:
        return {
            "code": self.code, "title": self.title, "title_en": self.title_en, "base_date": self.base_date,
            "target_year": self.target_year, "unit": self.unit, "department": self.department,
            "position": self.position, "officer": self.officer, "phone": self.phone, "source": self.source,
            "notes": self.notes, "memos": self.memos,
            "tables": [{"header_rows": len(t.header), "rows": len(t.rows), "columns": t.width} for t in self.tables],
        }

    def to_dict(self) -> dict[str, Any]:
        def cells(rows):
            return [[{"r": c.row, "c": c.col, "rs": c.row_span, "cs": c.col_span, "p": c.paras} for c in row] for row in rows]
        data = self.to_summary()
        data["tables"] = [{"header": cells(t.header), "rows": cells(t.rows)} for t in self.tables]
        data["meta_line"] = self.meta_line
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HwpStatistic":
        def cells(rows):
            out = []
            for row in rows:
                built, by_key = [], {}
                for c in row:
                    key = (c["r"], c["c"])
                    by_key.setdefault(key, Cell(c["r"], c["c"], c["rs"], c["cs"], c["p"]))
                    built.append(by_key[key])
                out.append(built)
            return out
        stat = cls(**{k: data.get(k) for k in ("code", "title", "title_en", "base_date", "target_year", "unit", "department",
                                                 "position", "officer", "phone", "source")})
        stat.notes, stat.memos, stat.meta_line = data.get("notes", []), data.get("memos", []), data.get("meta_line", "")
        # 같은 칸이 여러 줄에 걸치면 같은 객체가 되도록 표 단위로 묶어서 되살린다
        for t in data.get("tables", []):
            registry: dict[tuple, Cell] = {}
            def rebuild(rows):
                out = []
                for row in rows:
                    built = []
                    for c in row:
                        key = (c["r"], c["c"], c["rs"], c["cs"], tuple(c["p"]))
                        registry.setdefault(key, Cell(c["r"], c["c"], c["rs"], c["cs"], c["p"]))
                        built.append(registry[key])
                    out.append(built)
                return out
            stat.tables.append(HwpTable(rebuild(t["header"]), rebuild(t["rows"])))
        return stat


def _is_numeric(text: str) -> bool:
    value = text.replace(" ", "")
    return bool(NUMERIC_RE.match(value)) or value in PLACEHOLDERS


def _collapse_columns(grid: list[list[Cell | None]]) -> list[list[Cell]]:
    """칸 병합 때문에 생긴 '같은 칸이 계속 이어지는 열'을 하나로 합친다(모든 줄에서 왼쪽 열과 같은 칸이면 버림)."""
    width = max(len(r) for r in grid)
    keep = [0] + [j for j in range(1, width) if any(row[j] is not row[j - 1] for row in grid)]
    return [[row[j] for j in keep] for row in grid]


def _split_header(grid: list[list[Cell]]) -> tuple[list[list[Cell]], list[list[Cell]]]:
    split = len(grid)
    for i, row in enumerate(grid):
        first = row[0]
        spans_from_above = i > 0 and first is grid[i - 1][0]
        label = first.text()
        values = [c.text() for c in row[1:] if c is not first]
        numeric = sum(1 for v in values if v and _is_numeric(v))
        header_like = any(word in first.all_text for word in HEADER_WORDS)
        if spans_from_above or (header_like and numeric < max(1, len(values) // 2)):
            continue
        if i == 0 and not values:
            continue
        split = i
        break
    return grid[:split], grid[split:]


def _contact(line: str, stat: HwpStatistic) -> bool:
    match = CONTACT_RE.match(line.strip())
    if not match:
        return False
    stat.department, stat.position, stat.officer, stat.phone, source = match.groups()
    stat.phone = stat.phone.strip()
    stat.source = (source or "").strip()
    return True


def _split_title(text: str) -> tuple[str, str]:
    """'정부조직 변천 Evolution of …' → ('정부조직 변천', 'Evolution of …'). 국문 끝(마지막 한글 + 닫는 괄호) 기준."""
    text = text.strip()
    last = max((m.end() for m in HANGUL.finditer(text)), default=0)
    while last < len(text) and text[last] in ")）]":
        last += 1
    kor, eng = text[:last].strip(), text[last:].strip()
    kor = kor.rstrip(" /·")
    return kor, eng.lstrip(" /")


def _parse_meta(stat: HwpStatistic, line: str) -> None:
    stat.meta_line = line
    date = BASE_DATE_RE.search(line)
    if date:
        y, m, d = (int(x) for x in date.groups())
        stat.base_date = f"{y:04d}-{m:02d}-{d:02d}"
        stat.target_year = y
    elif BASE_YEAR_RE.search(line):
        stat.target_year = int(BASE_YEAR_RE.search(line).group(1))
    unit = UNIT_RE.search(line)
    if unit:
        stat.unit = unit.group(1).strip()


def parse(data: bytes) -> list[HwpStatistic]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise HwpxError("한글 파일을 열 수 없습니다. .hwpx 형식(한글 2014 이후 '다른 이름으로 저장 → HWPX')인지 확인하세요.") from error
    sections = sorted((n for n in zf.namelist() if re.match(r"Contents/section\d+\.xml$", n)),
                      key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)))
    if not sections:
        raise HwpxError("한글 문서 본문(Contents/section*.xml)을 찾지 못했습니다.")
    stats: list[HwpStatistic] = []
    current: HwpStatistic | None = None
    for name in sections:
        root = ET.fromstring(zf.read(name))
        for p in root.iter():
            if _local(p.tag) != "p" or not _is_top_paragraph(p, root):
                continue
            memos = _memos(p)
            text = _para_text(p)
            for tbl in _tables_in(p):
                grid = _grid(tbl)
                if not grid:
                    continue
                width = max(len(r) for r in grid)
                first = grid[0][0]
                if width == 1:
                    titled = [row[0] for row in grid if row[0] and CODE_RE.match(" ".join(row[0].paras))]
                    if titled:
                        # 장·절 머리 상자(여러 줄)는 마지막 표 번호를 쓰고, 같은 표 번호가 다시 나오면(영문 페이지 등) 이어 쓴다
                        joined = " ".join(titled[-1].paras)
                        code = CODE_RE.match(joined).group(1)
                        kor, eng = _split_title(joined[CODE_RE.match(joined).end():])
                        if not HANGUL.search(kor):
                            kor = _bookmark_title(tbl, code)
                        existing = next((st for st in stats if st.code == code), None)
                        if existing:
                            existing.title = existing.title or kor
                            existing.title_en = existing.title_en or eng
                            current = existing
                        else:
                            current = HwpStatistic(code=code, title=kor, title_en=eng)
                            stats.append(current)
                    continue
                if current is None or width < 2:
                    continue
                grid = _collapse_columns([[c for c in row] for row in grid])
                if len({id(c) for c in grid[0]}) == 1 and ("기준" in grid[0][0].all_text or "단위" in grid[0][0].all_text):
                    if not current.meta_line:
                        _parse_meta(current, grid[0][0].all_text)
                    grid = grid[1:]
                    if not grid:
                        continue
                    grid = _collapse_columns(grid)
                header, rows = _split_header(grid)
                table = HwpTable(header, rows)
                previous = current.tables[-1] if current.tables else None
                if previous and (not header or table.signature() == previous.signature()) and previous.width == table.width:
                    previous.rows += rows
                else:
                    current.tables.append(table)
            if current is None:
                continue
            current.memos += memos
            if not text:
                continue
            if text.startswith("*") and _contact(text, current):
                continue
            if current.tables and NOTE_RE.match(text):
                current.notes.append(text)
    for stat in stats:
        if not stat.title and stat.tables:
            stat.title = stat.code
    return stats


def _is_top_paragraph(p: ET.Element, root: ET.Element) -> bool:
    """본문 문단만(표 칸·메모 안의 문단 제외). 부모를 따라가며 tc/fieldBegin이 있는지 본다."""
    return p in _top_paragraphs(root)


_TOP_CACHE: dict[int, set] = {}


def _top_paragraphs(root: ET.Element) -> set:
    key = id(root)
    if key not in _TOP_CACHE:
        _TOP_CACHE.clear()
        tops = set()

        def rec(node: ET.Element, inside: bool) -> None:
            for child in node:
                tag = _local(child.tag)
                if tag == "p" and not inside:
                    tops.add(child)
                rec(child, inside or tag in ("tc", "fieldBegin", "drawText"))

        rec(root, False)
        _TOP_CACHE[key] = tops
    return _TOP_CACHE[key]


def _table_memos(tbl: ET.Element) -> list[str]:
    memos = []
    for node in tbl.iter():
        if _local(node.tag) == "p":
            memos += _memos(node)
    return memos


def _bookmark_title(tbl: ET.Element, code: str) -> str:
    for node in tbl.iter():
        name = node.get("name") or ""
        if _local(node.tag) == "bookmark" and name.startswith(code) and HANGUL.search(name):
            kor, _ = _split_title(name[len(code):])
            return kor
    return ""
