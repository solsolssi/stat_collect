"""통계 연결표: 제출 엑셀의 시트 이름 → 연보 표 번호·제목·담당자·통계별 기준."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path


def normalize_name(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


@dataclass
class RegistryEntry:
    sheet_name: str
    yearbook_code: str
    title: str = ""
    unit: str = ""
    base_date: str = ""
    source: str = ""
    owner_email: str = ""
    growth_threshold: float | None = None
    total_rule: str = ""    # 예: "계=부+처+청+위원회" (여러 개는 ; 로 구분)
    owner_name: str = ""    # 담당 부서·직급·이름 (한글 원고에서 채움)
    owner_phone: str = ""


COLUMNS = ["sheet_name", "yearbook_code", "title", "unit", "base_date", "source", "owner_email",
           "growth_threshold", "total_rule", "owner_name", "owner_phone"]


class Registry:
    def __init__(self, entries: list[RegistryEntry]):
        self.entries = entries
        self._by_sheet = {normalize_name(entry.sheet_name): entry for entry in entries}

    def find(self, sheet_name: str) -> RegistryEntry | None:
        return self._by_sheet.get(normalize_name(sheet_name))

    def by_code(self, code: str) -> RegistryEntry | None:
        return next((entry for entry in self.entries if entry.yearbook_code == code), None)

    @classmethod
    def load(cls, path: Path) -> "Registry":
        entries: list[RegistryEntry] = []
        if not path.exists():
            return cls(entries)
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for line_no, row in enumerate(csv.DictReader(handle), start=2):
                sheet = normalize_name(row.get("sheet_name", ""))
                code = (row.get("yearbook_code") or "").strip()
                if not sheet and not code:
                    continue
                if not sheet or not code:
                    raise ValueError(f"연결표 {line_no}행: sheet_name과 yearbook_code는 모두 필요합니다.")
                threshold = (row.get("growth_threshold") or "").strip()
                entries.append(
                    RegistryEntry(
                        sheet_name=sheet,
                        yearbook_code=code,
                        title=(row.get("title") or "").strip(),
                        unit=(row.get("unit") or "").strip(),
                        base_date=(row.get("base_date") or "").strip(),
                        source=(row.get("source") or "").strip(),
                        owner_email=(row.get("owner_email") or "").strip(),
                        growth_threshold=float(threshold) if threshold else None,
                        total_rule=(row.get("total_rule") or "").strip(),
                        owner_name=(row.get("owner_name") or "").strip(),
                        owner_phone=(row.get("owner_phone") or "").strip(),
                    )
                )
        seen: set[str] = set()
        for entry in entries:
            key = normalize_name(entry.sheet_name)
            if key in seen:
                raise ValueError(f"연결표에 같은 시트 이름이 두 번 있습니다: {entry.sheet_name}")
            seen.add(key)
        return cls(entries)

    def save(self, path: Path) -> None:
        """연결표를 CSV로 다시 쓴다(임시 파일에 쓴 뒤 바꿔치기)."""
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(COLUMNS)
            for e in self.entries:
                writer.writerow([e.sheet_name, e.yearbook_code, e.title, e.unit, e.base_date, e.source, e.owner_email,
                                 "" if e.growth_threshold is None else e.growth_threshold, e.total_rule,
                                 e.owner_name, e.owner_phone])
        tmp.replace(path)
