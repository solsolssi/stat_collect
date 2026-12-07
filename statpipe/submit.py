"""제출 웹페이지의 계정·세션·업로드·미리 검증.

- 계정은 관리자가 명령으로 만든다: python -m statpipe add-user 아이디 --name 이름 --email 메일 [--admin]
  (비밀번호는 그 자리에서 직접 입력, DB에는 PBKDF2 해시만 저장)
- 업로드한 엑셀은 제출 폴더(inbox)에 '날짜시각_아이디_원래이름'으로 저장된다.
- 한글 원고(.hwpx)도 제출 폴더에 저장한다. 원고에서 읽은 통계로 연결표를 채우고 DB(hwp_statistics)에 남긴다
  (이 값으로 관리자가 통합개방관리시스템 업로드 파일을 만든다). 검증·적재는 정기 실행이 맡는다.
- 제출이 들어오면 웹페이지가 바로 정기 실행(Airflow)을 요청한다(statpipe.trigger).
- 저장 직후 변환·검증만 미리 돌려 결과를 보여준다(DB에는 아무것도 적재하지 않음).
  실제 적재는 Airflow 정기 실행 때 이뤄진다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from statpipe import transform as transform_mod
from statpipe import validate as validate_mod
from statpipe.config import Settings
from statpipe.db import Database
from statpipe.models import SEVERITY_ERROR, SEVERITY_WARNING, CollectedFile
from statpipe.registry import Registry

PBKDF2_ROUNDS = 260_000
SESSION_HOURS = 12
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
ALLOWED_SUFFIXES = {".xlsx", ".xlsm"}
HWPX_SUFFIXES = {".hwpx"}
LOGIN_FAIL_LIMIT = 5            # 이 횟수만큼 틀리면
LOGIN_LOCK_MINUTES = 10         # 이 시간 동안 그 아이디 로그인을 막는다(외부 공개 시 비밀번호 대입 방지)
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,40}$")


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


# ---- 비밀번호 ---------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, digest = stored.split("$")
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(rounds)).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, digest)


# ---- 계정·세션 --------------------------------------------------------------
class Accounts:
    _failures: dict[str, list[datetime]] = {}
    _lock = threading.Lock()

    def __init__(self, db: Database):
        self.db = db

    def is_locked(self, username: str) -> bool:
        cutoff = now() - timedelta(minutes=LOGIN_LOCK_MINUTES)
        with self._lock:
            recent = [t for t in self._failures.get(username, []) if t > cutoff]
            self._failures[username] = recent
            return len(recent) >= LOGIN_FAIL_LIMIT

    def _fail(self, username: str) -> None:
        with self._lock:
            self._failures.setdefault(username, []).append(now())

    def count(self) -> int:
        return self.db.query("SELECT COUNT(*) AS n FROM web_users")[0]["n"]

    def get(self, username: str) -> dict[str, Any] | None:
        rows = self.db.query("SELECT username, name, email, is_admin FROM web_users WHERE username = ?", (username,))
        return rows[0] if rows else None

    def list(self) -> list[dict[str, Any]]:
        return self.db.query("SELECT username, name, email, is_admin, created_at FROM web_users ORDER BY username")

    def add(self, username: str, password: str, *, name: str = "", email: str = "", is_admin: bool = False) -> None:
        if not USERNAME_RE.match(username):
            raise ValueError("아이디는 영문·숫자·. _ - 로 2~40자여야 합니다.")
        if len(password) < 8:
            raise ValueError("비밀번호는 8자 이상이어야 합니다.")
        if self.get(username):
            raise ValueError(f"이미 있는 아이디입니다: {username}")
        with self.db.connect() as conn:
            self.db.execute(
                conn,
                "INSERT INTO web_users (username, name, email, password_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (username, name, email, hash_password(password), 1 if is_admin else 0, now().isoformat(sep=" ")),
            )

    def set_password(self, username: str, password: str) -> None:
        if len(password) < 8:
            raise ValueError("비밀번호는 8자 이상이어야 합니다.")
        with self.db.connect() as conn:
            cur = self.db.execute(conn, "UPDATE web_users SET password_hash = ? WHERE username = ?", (hash_password(password), username))
            if cur.rowcount == 0:
                raise ValueError(f"없는 아이디입니다: {username}")
            self.db.execute(conn, "DELETE FROM web_sessions WHERE username = ?", (username,))

    def login(self, username: str, password: str) -> str | None:
        if self.is_locked(username):
            return None
        rows = self.db.query("SELECT password_hash FROM web_users WHERE username = ?", (username,))
        if not rows or not verify_password(password, rows[0]["password_hash"]):
            self._fail(username)
            return None
        with self._lock:
            self._failures.pop(username, None)
        token = secrets.token_urlsafe(32)
        expires = (now() + timedelta(hours=SESSION_HOURS)).isoformat(sep=" ")
        with self.db.connect() as conn:
            self.db.execute(conn, "DELETE FROM web_sessions WHERE expires_at < ?", (now().isoformat(sep=" "),))
            self.db.execute(conn, "INSERT INTO web_sessions (token, username, expires_at) VALUES (?, ?, ?)", (token, username, expires))
        return token

    def user_for(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        rows = self.db.query("SELECT username, expires_at FROM web_sessions WHERE token = ?", (token,))
        if not rows or rows[0]["expires_at"] < now().isoformat(sep=" "):
            return None
        return self.get(rows[0]["username"])

    def logout(self, token: str | None) -> None:
        if token:
            with self.db.connect() as conn:
                self.db.execute(conn, "DELETE FROM web_sessions WHERE token = ?", (token,))


# ---- 업로드 -----------------------------------------------------------------
def safe_filename(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ()가-힣]", "_", name).strip(" .")
    return name[:120] or "제출파일.xlsx"


class SubmissionError(ValueError):
    pass


def save_and_preview(settings: Settings, db: Database, *, username: str, original_name: str, data: bytes) -> int:
    """파일을 제출 폴더에 저장하고 미리 검증한 뒤 제출 번호를 돌려준다."""
    original_name = safe_filename(original_name)
    suffix = Path(original_name).suffix.lower()
    if suffix == ".hwp":
        raise SubmissionError("한글 파일은 .hwpx로 저장해서 올려 주세요(한글에서 '다른 이름으로 저장' → 파일 형식 HWPX).")
    if suffix in HWPX_SUFFIXES:
        return save_hwpx(settings, db, username=username, original_name=original_name, data=data)
    if suffix not in ALLOWED_SUFFIXES:
        raise SubmissionError("엑셀(.xlsx) 또는 한글 원고(.hwpx) 파일만 올릴 수 있습니다.")
    if not data:
        raise SubmissionError("빈 파일입니다.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise SubmissionError(f"파일이 너무 큽니다(최대 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB).")
    if not data.startswith(b"PK"):
        raise SubmissionError("엑셀 파일 형식이 아닙니다. 엑셀에서 .xlsx로 저장해 다시 올려 주세요.")

    file_hash = hashlib.sha256(data).hexdigest()
    settings.inbox.mkdir(parents=True, exist_ok=True)
    stamp = now().strftime("%Y%m%d-%H%M%S")
    stored_name = f"{stamp}_{username}_{original_name}"
    target = settings.inbox / stored_name
    already = db.file_status(file_hash)
    duplicate_in_inbox = any(
        p.is_file() and p.suffix.lower() in ALLOWED_SUFFIXES and hashlib.sha256(p.read_bytes()).hexdigest() == file_hash
        for p in settings.inbox.iterdir()
    )
    if not already and not duplicate_in_inbox:
        target.write_bytes(data)

    # 미리 검증 (DB에 쓰지 않음)
    registry = Registry.load(settings.registry)
    preview_file = target if target.exists() else None
    if preview_file is None:
        preview_dir = settings.runs / "_preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        preview_file = preview_dir / stored_name
        preview_file.write_bytes(data)
    collected = CollectedFile(file_name=original_name, file_hash=file_hash, inbox_path=str(target), work_path=str(preview_file))
    try:
        tables = transform_mod.transform_file(collected, registry, settings.validation.allowed_placeholders)
    except Exception as error:  # 깨진 파일
        tables = []
        issues = [{"severity": SEVERITY_ERROR, "sheet_name": "(파일)", "yearbook_code": "", "row_no": None,
                   "column_name": "", "rule_id": "R13", "message": f"파일을 읽지 못했습니다: {error}"}]
    else:
        issue_objs = validate_mod.validate_tables(
            tables, registry=registry, db=db,
            target_year=settings.validation.resolved_target_year(),
            growth_threshold=settings.validation.growth_threshold,
        )
        issues = [i.to_dict() for i in issue_objs]
    finally:
        if preview_file != target and preview_file.exists():
            preview_file.unlink()

    result = {
        "status": "이미 처리됨" if already else ("이미 제출 폴더에 있음" if duplicate_in_inbox else "제출됨"),
        "processed_status": already or "",
        "tables": [
            {"sheet_name": t.sheet_name, "yearbook_code": t.yearbook_code, "title": t.title, "status": t.status,
             "kind": t.kind, "note": t.note, "rows": len(t.rows), "columns": t.columns}
            for t in tables
        ],
        "issues": issues,
    }
    errors = sum(1 for i in issues if i["severity"] == SEVERITY_ERROR)
    warnings = sum(1 for i in issues if i["severity"] == SEVERITY_WARNING)
    with db.connect() as conn:
        next_id = (db.execute(conn, "SELECT COALESCE(MAX(id), 0) + 1 FROM web_submissions").fetchone()[0])
        db.execute(
            conn,
            "INSERT INTO web_submissions (id, submitted_at, username, original_name, stored_name, file_hash, tables, errors, warnings, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (next_id, now().isoformat(sep=" "), username, original_name, stored_name if result["status"] == "제출됨" else "",
             file_hash, len(tables), errors, warnings, json.dumps(result, ensure_ascii=False)),
        )
    return int(next_id)


def _insert_submission(db: Database, *, username: str, original_name: str, stored_name: str, file_hash: str,
                       tables: int, errors: int, warnings: int, result: dict[str, Any]) -> int:
    with db.connect() as conn:
        next_id = db.execute(conn, "SELECT COALESCE(MAX(id), 0) + 1 FROM web_submissions").fetchone()[0]
        db.execute(
            conn,
            "INSERT INTO web_submissions (id, submitted_at, username, original_name, stored_name, file_hash, tables, errors, warnings, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (next_id, now().isoformat(sep=" "), username, original_name, stored_name, file_hash, tables, errors, warnings,
             json.dumps(result, ensure_ascii=False)),
        )
    return int(next_id)


def save_hwpx(settings: Settings, db: Database, *, username: str, original_name: str, data: bytes) -> int:
    """한글 원고를 저장하고, 원고에서 읽은 통계를 미리 보여 준 뒤 DB에 남긴다."""
    from statpipe import hwpx as hwpx_mod

    if not data:
        raise SubmissionError("빈 파일입니다.")
    if len(data) > MAX_UPLOAD_BYTES * 3:
        raise SubmissionError(f"파일이 너무 큽니다(최대 {MAX_UPLOAD_BYTES * 3 // (1024 * 1024)}MB).")
    file_hash = hashlib.sha256(data).hexdigest()
    try:
        stats = hwpx_mod.parse(data)
    except Exception as error:
        raise SubmissionError(f"한글 원고를 읽지 못했습니다: {error}") from error
    if not stats:
        raise SubmissionError("원고에서 통계(표 번호가 있는 제목 상자)를 찾지 못했습니다. 연보 원고 양식인지 확인해 주세요.")
    settings.inbox.mkdir(parents=True, exist_ok=True)
    stored_name = f"{now():%Y%m%d-%H%M%S}_{username}_{original_name}"
    already = db.file_status(file_hash)
    duplicate_in_inbox = any(
        p.is_file() and p.suffix.lower() in HWPX_SUFFIXES and hashlib.sha256(p.read_bytes()).hexdigest() == file_hash
        for p in settings.inbox.iterdir()
    )
    if not already and not duplicate_in_inbox:
        (settings.inbox / stored_name).write_bytes(data)
    from statpipe import hwpx_tables
    hwpx_tables.sync_registry(settings.registry, stats)   # 연결표에 표 번호·담당자 등록(현황 화면에 바로 보이게)

    registry = Registry.load(settings.registry)
    db.sync_registry(registry.entries)   # Superset 대시보드(v_stat_status)도 다음 실행을 기다리지 않고 바로 반영
    issues: list[dict[str, Any]] = []

    def issue(severity: str, code: str, message: str) -> None:
        issues.append({"severity": severity, "sheet_name": code, "yearbook_code": code, "row_no": None,
                       "column_name": "", "rule_id": "H", "message": message})

    target_year = settings.validation.resolved_target_year()
    summaries = []
    for stat in stats:
        has_table = any(t.rows for t in stat.tables)
        if not has_table:
            issue("참고", stat.code, "값이 있는 표가 없습니다(그림 등) — 업로드 파일을 만들지 않습니다.")
        else:
            if not stat.target_year:
                issue(SEVERITY_WARNING, stat.code, "기준일 줄('(2025. 12. 31. 기준)')을 찾지 못했습니다.")
            elif stat.target_year != target_year:
                issue(SEVERITY_WARNING, stat.code, f"원고 기준일 연도({stat.target_year})가 이번 기준 연도({target_year})와 다릅니다.")
            if not stat.unit:
                issue("참고", stat.code, "단위 표시('(단위: …)')가 없습니다.")
            if len([t for t in stat.tables if t.rows]) > 1:
                issue("참고", stat.code, f"모양이 다른 표가 {len(stat.tables)}개 있습니다(업로드 때 시스템 양식과 맞는 표를 씁니다).")
        for memo in stat.memos:
            issue(SEVERITY_WARNING, stat.code, f"원고 메모: {memo}")
        if registry.by_code(stat.code) is None and has_table:
            issue("참고", stat.code, "연결표에 없는 표 번호입니다.")
        summaries.append(stat.to_summary())
    errors = sum(1 for i in issues if i["severity"] == SEVERITY_ERROR)
    warnings = sum(1 for i in issues if i["severity"] == SEVERITY_WARNING)
    status = "이미 처리됨" if already else ("이미 제출 폴더에 있음" if duplicate_in_inbox else "제출됨")
    result = {"status": status, "processed_status": already or "", "kind": "hwpx", "statistics": summaries, "issues": issues}
    sid = _insert_submission(db, username=username, original_name=original_name,
                             stored_name=stored_name if status == "제출됨" else "",
                             file_hash=file_hash, tables=len(stats), errors=errors, warnings=warnings, result=result)
    stamp = now().isoformat(sep=" ")
    with db.connect() as conn:
        next_id = db.execute(conn, "SELECT COALESCE(MAX(id), 0) FROM hwp_statistics").fetchone()[0]
        for stat in stats:
            next_id += 1
            db.execute(
                conn,
                "INSERT INTO hwp_statistics (id, submission_id, yearbook_code, title, target_year, submitted_by, submitted_at, data_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (next_id, sid, stat.code, stat.title, stat.target_year, username, stamp, json.dumps(stat.to_dict(), ensure_ascii=False)),
            )
    return sid


def latest_hwp_statistics(db: Database) -> list[dict[str, Any]]:
    """통계별로 가장 최근에 제출된 원고 내용."""
    return db.query(
        """SELECT h.* FROM hwp_statistics h
           JOIN (SELECT yearbook_code, MAX(id) AS id FROM hwp_statistics GROUP BY yearbook_code) last ON last.id = h.id
           ORDER BY h.yearbook_code"""
    )


def submissions(db: Database, username: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    if username:
        return db.query(
            "SELECT id, submitted_at, username, original_name, tables, errors, warnings, result_json, file_hash FROM web_submissions WHERE username = ? ORDER BY id DESC LIMIT ?",
            (username, limit),
        )
    return db.query(
        "SELECT id, submitted_at, username, original_name, tables, errors, warnings, result_json, file_hash FROM web_submissions ORDER BY id DESC LIMIT ?",
        (limit,),
    )


def parse_multipart_all(content_type: str, body: bytes) -> list[tuple[str, str | None, bytes]]:
    """같은 이름으로 여러 파일을 올린 경우까지 [(필드, 파일이름, 값)] 목록으로."""
    from email.parser import BytesParser
    from email.policy import HTTP

    message = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    parts = []
    if message.is_multipart():
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name:
                parts.append((name, part.get_filename(), part.get_payload(decode=True) or b""))
    return parts


def parse_multipart(content_type: str, body: bytes) -> dict[str, tuple[str | None, bytes]]:
    """multipart/form-data 를 {필드: (파일이름 또는 None, 값)} 으로. (파이썬 3.13에서 cgi 모듈이 없어져 직접 처리)"""
    from email.parser import BytesParser
    from email.policy import HTTP

    message = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    fields: dict[str, tuple[str | None, bytes]] = {}
    if not message.is_multipart():
        return fields
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        fields[name] = (filename, part.get_payload(decode=True) or b"")
    return fields
