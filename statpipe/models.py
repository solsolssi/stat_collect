"""단계 사이에 주고받는 자료 구조. 모두 JSON으로 저장할 수 있는 형태로 둔다."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# 검수 보조 프로그램(statyearbook-)과 같은 상태 이름을 쓴다.
SEVERITY_ERROR = "오류 의심"
SEVERITY_WARNING = "확인 필요"
SEVERITY_INFO = "참고"
SEVERITY_ORDER = {SEVERITY_ERROR: 0, SEVERITY_WARNING: 1, SEVERITY_INFO: 2}

# 표(시트) 처리 결과
STATUS_OK = "정상"
STATUS_WARNING = "확인 필요"
STATUS_ERROR = "오류 의심"
STATUS_SKIPPED = "건너뜀"

KIND_SERIES = "series"          # 시트1형: 기준년도 + 숫자 열
KIND_UNSUPPORTED = "unsupported"  # 시트2형(연혁·설명문) 등 이번 범위 밖


@dataclass
class CollectedFile:
    file_name: str
    file_hash: str
    inbox_path: str
    work_path: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TableData:
    file_name: str
    file_hash: str
    sheet_name: str
    kind: str
    columns: list[str] = field(default_factory=list)
    # rows: [{"period": "2025", "row_no": 14, "values": {"부": {"text": "19", "num": 19.0, "kind": "number"}}}]
    rows: list[dict[str, Any]] = field(default_factory=list)
    yearbook_code: str = ""
    title: str = ""
    note: str = ""          # 건너뛴 이유 등
    status: str = ""        # 검증 후 채움

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableData":
        return cls(**data)

    @property
    def key(self) -> str:
        return f"{self.file_name}::{self.sheet_name}"


@dataclass
class Issue:
    file_name: str
    sheet_name: str
    yearbook_code: str
    rule_id: str
    severity: str
    message: str
    row_no: int | None = None
    column_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Issue":
        return cls(**data)
