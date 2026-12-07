"""Airflow DAG: 매일 새벽 2시(한국 시간) 통계수집·검수 5단계를 순서대로 실행한다.

  ① collect → ② transform → ③ validate → ④ notify → ⑤ load

설치
  이 파일을 Airflow의 dags 폴더에 복사한다. 프로그램 폴더(stat-collect-pipeline)는 아래 순서로 찾는다.
    1) 환경변수 STATPIPE_HOME
    2) dags 폴더와 나란히 있는 stat-collect-pipeline  (예: ~/airflow/dags 옆의 ~/airflow/stat-collect-pipeline)
    3) 이 파일이 프로그램 폴더의 dags 안에 그대로 있을 때 그 상위 폴더
  설정 파일은 <프로그램 폴더>/config/settings.toml (다른 곳이면 환경변수 STATPIPE_CONFIG).

각 단계는 같은 실행 ID의 실행 폴더로 결과를 넘기므로, 실패한 작업만 다시 실행(Clear)하면 된다.
Airflow 2.4 이상과 3.x에서 동작하도록 작성했다.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pendulum

try:  # Airflow 3
    from airflow.sdk import dag, task
except ImportError:  # Airflow 2
    from airflow.decorators import dag, task

KST = ZoneInfo("Asia/Seoul")
_HERE = os.path.dirname(os.path.abspath(__file__))


def _find_home() -> str:
    candidates = [
        os.environ.get("STATPIPE_HOME", ""),
        os.path.join(os.path.dirname(_HERE), "stat-collect-pipeline"),
        os.path.dirname(_HERE),
    ]
    for path in candidates:
        if path and os.path.isfile(os.path.join(path, "statpipe", "__init__.py")):
            return os.path.abspath(path)
    raise RuntimeError(
        "stat-collect-pipeline 폴더를 찾지 못했습니다. 환경변수 STATPIPE_HOME에 폴더 경로를 넣어 주세요. "
        f"찾아본 곳: {[c for c in candidates if c]}"
    )


def _run_id(context: dict) -> str:
    """Airflow 실행 하나 = 파이프라인 실행 하나. 실행 폴더 이름으로 쓸 수 있게 바꾼다."""
    logical = context.get("logical_date") or context.get("data_interval_end") or datetime.now(KST)
    stamp = logical.astimezone(KST).strftime("%Y%m%d-%H%M%S")
    suffix = re.sub(r"[^A-Za-z0-9]+", "", str(context.get("run_id", "")))[-6:]
    return f"{stamp}-{suffix}" if suffix else stamp


def _step(name: str, run_id: str) -> dict:
    home = _find_home()
    if home not in sys.path:
        sys.path.insert(0, home)
    from statpipe.pipeline import open_pipeline

    config = os.environ.get("STATPIPE_CONFIG") or os.path.join(home, "config", "settings.toml")
    result = open_pipeline(config, run_id).run_step(name)
    print(f"[{name}] 실행 ID {run_id}: {result}")
    return result


# 주의: 작업 인자 이름으로 run_id 를 쓰면 Airflow 3에서 예약어 충돌로 실패한다(pipeline_run_id 사용).
@dag(
    dag_id="stat_collect_review",
    description="통계 제출 엑셀 수집 → 변환 → 검증 → 알림 → 적재",
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Seoul"),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=10)},
    tags=["통계연보", "statpipe"],
)
def stat_collect_review():
    @task
    def make_run_id(**context) -> str:
        return _run_id(context)

    @task
    def collect(pipeline_run_id: str) -> str:
        _step("collect", pipeline_run_id)
        return pipeline_run_id

    @task
    def transform(pipeline_run_id: str) -> str:
        _step("transform", pipeline_run_id)
        return pipeline_run_id

    @task
    def validate(pipeline_run_id: str) -> str:
        _step("validate", pipeline_run_id)
        return pipeline_run_id

    @task
    def notify(pipeline_run_id: str) -> str:
        _step("notify", pipeline_run_id)
        return pipeline_run_id

    @task
    def load(pipeline_run_id: str) -> str:
        _step("load", pipeline_run_id)
        return pipeline_run_id

    load(notify(validate(transform(collect(make_run_id())))))


stat_collect_review()
