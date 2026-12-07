"""⑤ 적재: 통과한 표를 DB에 넣고, 원본 파일을 보관 폴더로 옮긴다."""

from __future__ import annotations

import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

from statpipe.db import Database
from statpipe.models import (
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_SKIPPED,
    STATUS_WARNING,
    CollectedFile,
    Issue,
    TableData,
)
from statpipe.status import ACTION_LOAD, action_for

FILE_LOADED = "적재"
FILE_PARTIAL = "일부 적재"
FILE_HELD = "보류"
FILE_SKIPPED = "건너뜀"


def loadable(table: TableData, load_on_warning: bool) -> bool:
    if not table.yearbook_code:
        return False
    if table.status == STATUS_OK:
        return True
    return table.status == STATUS_WARNING and load_on_warning


def file_status(tables: list[TableData], loaded_keys: set[str]) -> str:
    loaded = [t for t in tables if t.key in loaded_keys]
    held = [t for t in tables if t.key not in loaded_keys and t.status in {STATUS_ERROR, STATUS_WARNING}]
    if loaded and not held and all(t.key in loaded_keys or t.status == STATUS_SKIPPED for t in tables):
        return FILE_LOADED if len(loaded) == len(tables) else FILE_PARTIAL
    if loaded:
        return FILE_PARTIAL
    if held:
        return FILE_HELD
    return FILE_SKIPPED


def move_to_archive(source: Path, archive: Path, run_id: str, status: str) -> str:
    if not source.exists():
        return ""
    target_dir = archive / run_id / status
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / source.name
    shutil.move(str(source), target)
    return str(target)


def load(run_id: str, files: list[CollectedFile], tables: list[TableData], issues: list[Issue], *,
         db: Database, archive: Path, load_on_warning: bool, move_files: bool = True) -> dict[str, Any]:
    loaded_keys: set[str] = set()
    table_results = []
    for table in tables:
        if not loadable(table, load_on_warning):
            continue
        counts = db.save_table(
            code=table.yearbook_code,
            sheet_name=table.sheet_name,
            columns=table.columns,
            rows=table.rows,
            file_hash=table.file_hash,
            run_id=run_id,
        )
        loaded_keys.add(table.key)
        table_results.append({"yearbook_code": table.yearbook_code, "sheet_name": table.sheet_name, **counts})

    db.record_issues(run_id, [issue.to_dict() for issue in issues])
    db.record_table_results(
        run_id,
        [
            {
                "file_name": t.file_name,
                "sheet_name": t.sheet_name,
                "yearbook_code": t.yearbook_code,
                "status": t.status,
                "action": ACTION_LOAD if t.key in loaded_keys else action_for(t, load_on_warning),
                "errors": sum(1 for i in issues if i.file_name == t.file_name and i.sheet_name == t.sheet_name and i.severity == SEVERITY_ERROR),
                "warnings": sum(1 for i in issues if i.file_name == t.file_name and i.sheet_name == t.sheet_name and i.severity == SEVERITY_WARNING),
            }
            for t in tables
        ],
    )

    by_file: dict[str, list[TableData]] = defaultdict(list)
    for table in tables:
        by_file[table.file_hash].append(table)
    file_results = []
    for collected in files:
        status = file_status(by_file.get(collected.file_hash, []), loaded_keys)
        db.record_file(file_hash=collected.file_hash, file_name=collected.file_name, run_id=run_id, status=status)
        archived = move_to_archive(Path(collected.inbox_path), archive, run_id, status) if move_files else ""
        file_results.append({"file_name": collected.file_name, "status": status, "archived_to": archived})

    return {"tables": table_results, "files": file_results}
