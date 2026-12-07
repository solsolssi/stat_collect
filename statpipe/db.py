"""적재 DB. 로컬 시험은 SQLite, 운영은 PostgreSQL을 같은 코드로 쓴다."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"
VIEWS_PATH = Path(__file__).resolve().parent.parent / "sql" / "views.sql"


def now_text() -> str:
    return datetime.now().isoformat(sep=" ", timespec="seconds")


class Database:
    def __init__(self, url: str):
        self.url = url
        if url.startswith("sqlite:///"):
            self.kind = "sqlite"
            self.path = Path(url[len("sqlite:///"):])
        elif url.startswith(("postgresql://", "postgres://")):
            self.kind = "postgres"
            self.path = None
        else:
            raise ValueError(f"지원하지 않는 DB 주소입니다: {url}")

    @contextmanager
    def connect(self) -> Iterator[Any]:
        if self.kind == "sqlite":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path)
        else:
            try:
                import psycopg
            except ImportError as error:  # pragma: no cover - 운영 환경에서만
                raise RuntimeError("PostgreSQL을 쓰려면 'pip install psycopg[binary]'가 필요합니다.") from error
            conn = psycopg.connect(self.url)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "postgres" else sql

    def execute(self, conn: Any, sql: str, params: tuple | list = ()) -> Any:
        cur = conn.cursor()
        cur.execute(self._sql(sql), params)
        return cur

    def init_schema(self) -> None:
        statements = [s.strip() for s in SCHEMA_PATH.read_text(encoding="utf-8").split(";") if s.strip()]
        views = [s.strip() for s in VIEWS_PATH.read_text(encoding="utf-8").split(";") if s.strip()]
        view_names = [re.search(r"CREATE VIEW (\w+)", v).group(1) for v in views]
        with self.connect() as conn:
            for statement in statements:
                self.execute(conn, statement)
            # 뷰는 정의가 바뀌어도 반영되도록 지웠다가 다시 만든다(의존 순서의 역순으로 삭제).
            for name in reversed(view_names):
                self.execute(conn, f"DROP VIEW IF EXISTS {name}")
            for view in views:
                self.execute(conn, view)

    def sync_registry(self, entries: list[Any]) -> None:
        """연결표 CSV 내용을 stat_registry 표로 그대로 옮긴다 (Superset에서 미제출 계산용)."""
        stamp = now_text()
        with self.connect() as conn:
            self.execute(conn, "DELETE FROM stat_registry")
            for e in entries:
                self.execute(
                    conn,
                    "INSERT INTO stat_registry (yearbook_code, sheet_name, title, chapter, unit, owner_email, growth_threshold, synced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (e.yearbook_code, e.sheet_name, e.title or e.sheet_name, e.yearbook_code.split("-")[0] + "장",
                     e.unit, e.owner_email, e.growth_threshold, stamp),
                )

    def set_settings(self, values: dict[str, Any]) -> None:
        stamp = now_text()
        with self.connect() as conn:
            for key, value in values.items():
                self.execute(
                    conn,
                    """
                    INSERT INTO pipeline_settings (key, value, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, "" if value is None else str(value), stamp),
                )

    def record_mail(self, *, kind: str, sent_by: str, recipients: list[str], messages: int, detail: str = "") -> None:
        with self.connect() as conn:
            self.execute(
                conn,
                "INSERT INTO mail_log (sent_at, kind, sent_by, recipients, messages, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (now_text(), kind, sent_by, ", ".join(recipients), messages, detail),
            )

    # ---- 조회 -------------------------------------------------------------
    def file_status(self, file_hash: str) -> str | None:
        with self.connect() as conn:
            row = self.execute(conn, "SELECT status FROM submission_files WHERE file_hash = ?", (file_hash,)).fetchone()
        return row[0] if row else None

    def observations(self, code: str) -> dict[tuple[str, str], str]:
        with self.connect() as conn:
            rows = self.execute(
                conn,
                "SELECT period, item, value_text FROM observations WHERE yearbook_code = ?",
                (code,),
            ).fetchall()
        return {(period, item): value for period, item, value in rows}

    def structure(self, code: str) -> list[str] | None:
        with self.connect() as conn:
            row = self.execute(conn, "SELECT columns_json FROM table_structures WHERE yearbook_code = ?", (code,)).fetchone()
        return json.loads(row[0]) if row else None

    # ---- 기록 -------------------------------------------------------------
    def save_table(self, *, code: str, sheet_name: str, columns: list[str], rows: list[dict], file_hash: str, run_id: str) -> dict[str, int]:
        """한 표의 값을 넣는다. 이미 있던 값이 바뀌면 이전 값을 수정 이력에 남긴다."""
        stamp = now_text()
        inserted = updated = unchanged = 0
        with self.connect() as conn:
            existing = {
                (period, item): value
                for period, item, value in self.execute(
                    conn,
                    "SELECT period, item, value_text FROM observations WHERE yearbook_code = ?",
                    (code,),
                ).fetchall()
            }
            for row in rows:
                for item in columns:
                    cell = row["values"].get(item)
                    if cell is None:
                        continue
                    key = (row["period"], item)
                    old = existing.get(key)
                    if old == cell["text"]:
                        unchanged += 1
                        continue
                    if old is None:
                        inserted += 1
                    else:
                        updated += 1
                        self.execute(
                            conn,
                            "INSERT INTO observation_revisions (yearbook_code, period, item, old_value_text, new_value_text, run_id, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (code, row["period"], item, old, cell["text"], run_id, stamp),
                        )
                    self.execute(
                        conn,
                        """
                        INSERT INTO observations (yearbook_code, period, item, value_text, value_num, source_file_hash, run_id, loaded_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (yearbook_code, period, item) DO UPDATE SET
                            value_text = excluded.value_text,
                            value_num = excluded.value_num,
                            source_file_hash = excluded.source_file_hash,
                            run_id = excluded.run_id,
                            loaded_at = excluded.loaded_at
                        """,
                        (code, row["period"], item, cell["text"], cell["num"], file_hash, run_id, stamp),
                    )
            self.execute(
                conn,
                """
                INSERT INTO table_structures (yearbook_code, sheet_name, columns_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (yearbook_code) DO UPDATE SET
                    sheet_name = excluded.sheet_name,
                    columns_json = excluded.columns_json,
                    updated_at = excluded.updated_at
                """,
                (code, sheet_name, json.dumps(columns, ensure_ascii=False), stamp),
            )
        return {"inserted": inserted, "updated": updated, "unchanged": unchanged}

    def record_file(self, *, file_hash: str, file_name: str, run_id: str, status: str) -> None:
        with self.connect() as conn:
            self.execute(
                conn,
                """
                INSERT INTO submission_files (file_hash, file_name, run_id, status, processed_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (file_hash) DO UPDATE SET
                    file_name = excluded.file_name, run_id = excluded.run_id,
                    status = excluded.status, processed_at = excluded.processed_at
                """,
                (file_hash, file_name, run_id, status, now_text()),
            )

    def record_issues(self, run_id: str, issues: list[dict]) -> None:
        with self.connect() as conn:
            self.execute(conn, "DELETE FROM validation_issues WHERE run_id = ?", (run_id,))
            for issue in issues:
                self.execute(
                    conn,
                    "INSERT INTO validation_issues (run_id, file_name, sheet_name, yearbook_code, row_no, column_name, rule_id, severity, message) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id, issue["file_name"], issue["sheet_name"], issue["yearbook_code"],
                        issue.get("row_no"), issue.get("column_name", ""), issue["rule_id"],
                        issue["severity"], issue["message"],
                    ),
                )

    def record_table_results(self, run_id: str, results: list[dict[str, Any]]) -> None:
        stamp = now_text()
        with self.connect() as conn:
            self.execute(conn, "DELETE FROM table_results WHERE run_id = ?", (run_id,))
            for r in results:
                self.execute(
                    conn,
                    "INSERT INTO table_results (run_id, file_name, sheet_name, yearbook_code, status, action, errors, warnings, processed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, r["file_name"], r["sheet_name"], r["yearbook_code"], r["status"], r["action"],
                     r["errors"], r["warnings"], stamp),
                )

    def query(self, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
        """읽기 전용 조회. 열 이름을 키로 하는 dict 목록을 돌려준다."""
        with self.connect() as conn:
            cur = self.execute(conn, sql, params)
            names = [d[0] for d in cur.description]
            return [dict(zip(names, row)) for row in cur.fetchall()]

    def record_run(self, run_id: str, summary: dict[str, Any]) -> None:
        with self.connect() as conn:
            self.execute(
                conn,
                """
                INSERT INTO pipeline_runs (run_id, finished_at, summary_json)
                VALUES (?, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET finished_at = excluded.finished_at, summary_json = excluded.summary_json
                """,
                (run_id, now_text(), json.dumps(summary, ensure_ascii=False)),
            )
