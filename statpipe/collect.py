"""① 수집: 제출 폴더에서 새로 들어온 엑셀·한글 원고(.hwpx)를 찾아 실행 폴더로 복사한다."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from statpipe.db import Database
from statpipe.models import CollectedFile

EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".hwpx"}


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_candidate(path: Path) -> bool:
    name = path.name
    # 엑셀이 열려 있을 때 생기는 ~$ 임시 파일, 숨김 파일은 건너뛴다.
    return path.is_file() and path.suffix.lower() in EXCEL_SUFFIXES and not name.startswith(("~$", "."))


def collect(inbox: Path, run_dir: Path, db: Database) -> tuple[list[CollectedFile], list[str]]:
    """새 파일 목록과, 이미 처리해서 건너뛴 파일 이름 목록을 돌려준다."""
    inbox.mkdir(parents=True, exist_ok=True)
    work = run_dir / "input"
    work.mkdir(parents=True, exist_ok=True)
    collected: list[CollectedFile] = []
    already: list[str] = []
    seen_hashes: set[str] = set()
    for path in sorted(p for p in inbox.iterdir() if is_candidate(p)):
        digest = file_digest(path)
        if digest in seen_hashes or db.file_status(digest) is not None:
            already.append(path.name)
            continue
        seen_hashes.add(digest)
        target = work / path.name
        shutil.copy2(path, target)
        collected.append(
            CollectedFile(
                file_name=path.name,
                file_hash=digest,
                inbox_path=str(path),
                work_path=str(target),
            )
        )
    return collected, already
