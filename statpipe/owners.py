"""통계 담당자 명단(config/owners.csv): 한글 원고의 '* 부서 직급 이름 (전화)'를 메일 주소로 잇는다.

원고에는 메일 주소가 없으므로 이 명단으로 찾는다. 명단에 없는 사람이 원고에 나오면
가상 주소(@example.go.kr)를 붙여 명단에 자동으로 추가한다 — 실제 주소로 바꾸기 전까지
가상 주소 앞 메일은 [mail] hold_domains 설정에 따라 보내지 않고 보관만 한다.
"""

from __future__ import annotations

import csv
import re
import threading
from pathlib import Path

COLUMNS = ["이름", "부서", "직급", "전화", "메일"]
FAKE_DOMAIN = "example.go.kr"
FAKE_DOMAINS = ["example.go.kr", "example.com"]
_lock = threading.Lock()


def path_for(registry_path: Path) -> Path:
    return registry_path.parent / "owners.csv"


def load(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [{k: (row.get(k) or "").strip() for k in COLUMNS} for row in csv.DictReader(handle) if (row.get("이름") or "").strip()]


def save(path: Path, rows: list[dict[str, str]]) -> None:
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def find(rows: list[dict[str, str]], name: str, department: str = "") -> dict[str, str] | None:
    same = [r for r in rows if r["이름"] == name]
    if len(same) > 1 and department:
        same = [r for r in same if r["부서"] == department] or same
    return same[0] if same else None


def ensure(path: Path, people: list[tuple[str, str, str, str]]) -> list[dict[str, str]]:
    """(이름, 부서, 직급, 전화) 목록 중 명단에 없는 사람을 가상 주소로 추가하고 전체 명단을 돌려준다."""
    with _lock:
        rows = load(path)
        changed = False
        for name, department, position, phone in people:
            if not name or find(rows, name, department):
                continue
            used = {r["메일"] for r in rows}
            n = len(rows) + 1
            while f"staff{n:03d}@{FAKE_DOMAIN}" in used:
                n += 1
            rows.append({"이름": name, "부서": department, "직급": position, "전화": phone,
                         "메일": f"staff{n:03d}@{FAKE_DOMAIN}"})
            changed = True
        if changed or not path.exists():
            save(path, rows)
        return rows


def is_fake(address: str, domains: list[str]) -> bool:
    domain = address.rsplit("@", 1)[-1].strip().lower() if "@" in address else ""
    return any(domain == d.lower() or domain.endswith("." + d.lower()) for d in domains)


def clean_name(text: str) -> str:
    return re.sub(r"\s+", "", text or "")
