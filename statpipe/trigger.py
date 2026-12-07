"""제출 직후 정기 실행(다섯 단계) 요청.

웹페이지에서 자료가 제출되면 새벽 2시를 기다리지 않고 바로 처리한다.
  airflow  'airflow dags trigger stat_collect_review' 로 Airflow에 실행을 요청한다(같은 맥의 Airflow).
           Airflow 화면에 실행 기록이 남고, 새벽 2시 실행과 겹치지 않는다(max_active_runs=1).
           요청이 실패하면(Airflow가 꺼져 있는 등) fallback_direct 설정에 따라 직접 실행한다.
  direct   웹페이지가 직접 다섯 단계를 실행한다(한 번에 하나씩).
  off      요청하지 않는다(새벽 2시에만 처리).
요청 결과는 trigger_log 표에 남고, 제출 결과 화면에 보인다.
"""

from __future__ import annotations

import os
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from statpipe.config import Settings
from statpipe.db import Database

_run_lock = threading.Lock()


def _log(db: Database, *, submission_id: int | None, by: str, mode: str, status: str, detail: str) -> int:
    with db.connect() as conn:
        next_id = db.execute(conn, "SELECT COALESCE(MAX(id), 0) + 1 FROM trigger_log").fetchone()[0]
        db.execute(conn, "INSERT INTO trigger_log (id, requested_at, submission_id, requested_by, mode, status, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (next_id, datetime.now().isoformat(sep=" ", timespec="seconds"), submission_id, by, mode, status, detail))
    return int(next_id)


def _update(db: Database, log_id: int, *, mode: str, status: str, detail: str) -> None:
    with db.connect() as conn:
        db.execute(conn, "UPDATE trigger_log SET mode = ?, status = ?, detail = ? WHERE id = ?", (mode, status, detail[:2000], log_id))


def latest_for(db: Database, submission_id: int) -> dict[str, Any] | None:
    rows = db.query("SELECT * FROM trigger_log WHERE submission_id = ? ORDER BY id DESC LIMIT 1", (submission_id,))
    return rows[0] if rows else None


def request(settings: Settings, db: Database, *, submission_id: int | None, by: str, wait: bool = False) -> int | None:
    """실행을 요청한다. 오래 걸릴 수 있으니 기본은 백그라운드로 하고 기록 번호를 돌려준다."""
    mode = settings.trigger.mode
    if mode == "off":
        return None
    log_id = _log(db, submission_id=submission_id, by=by, mode=mode, status="요청함", detail="")
    worker = threading.Thread(target=_work, args=(settings, db, log_id), daemon=True, name=f"statpipe-trigger-{log_id}")
    worker.start()
    if wait:
        worker.join()
    return log_id


def _work(settings: Settings, db: Database, log_id: int) -> None:
    mode = settings.trigger.mode
    if mode == "airflow":
        ok, detail = _airflow(settings)
        if ok:
            _update(db, log_id, mode="airflow", status="요청함", detail=detail)
            return
        if not settings.trigger.fallback_direct:
            _update(db, log_id, mode="airflow", status="실패", detail=detail)
            return
        _update(db, log_id, mode="direct", status="실행 중", detail=f"Airflow 요청 실패 → 직접 실행: {detail}")
    else:
        _update(db, log_id, mode="direct", status="실행 중", detail="")
    _direct(settings, db, log_id)


def _airflow(settings: Settings) -> tuple[bool, str]:
    trig = settings.trigger
    binary = Path(os.path.expanduser(trig.airflow_bin))
    if not binary.exists():
        return False, f"Airflow 명령을 찾지 못함: {binary}"
    env = dict(os.environ, AIRFLOW_HOME=os.path.expanduser(trig.airflow_home))
    try:
        proc = subprocess.run([str(binary), "dags", "trigger", trig.dag_id], capture_output=True, text=True,
                              timeout=120, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"{type(error).__name__}: {error}"
    output = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        return False, f"종료 코드 {proc.returncode}: {output[-800:]}"
    return True, "Airflow에 실행을 요청했습니다. " + output[-400:]


def _direct(settings: Settings, db: Database, log_id: int) -> None:
    from statpipe.pipeline import Pipeline

    with _run_lock:   # 웹페이지 안에서는 한 번에 하나씩
        try:
            pipeline = Pipeline(settings, datetime.now().strftime("%Y%m%d-%H%M%S") + "-web")
            summary = pipeline.run_all().get("load", {})
            _update(db, log_id, mode="direct", status="완료",
                    detail=f"실행 {pipeline.run_id}: 파일 {summary.get('files')} · 적재 표 {summary.get('loaded_tables')} · 검증 항목 {summary.get('issues')}")
        except Exception as error:  # 실패해도 새벽 2시 실행이 다시 처리한다
            _update(db, log_id, mode="direct", status="실패", detail=f"{type(error).__name__}: {error}")
