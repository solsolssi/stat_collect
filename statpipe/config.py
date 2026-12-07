"""settings.toml을 읽어 경로·DB·검증·연동·메일 설정을 만든다."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "settings.toml"


@dataclass
class ValidationSettings:
    target_year: int = 0
    growth_threshold: float = 0.30
    allowed_placeholders: list[str] = field(default_factory=lambda: ["-", "…", "x", "X"])
    load_on_warning: bool = True

    def resolved_target_year(self, today: date | None = None) -> int:
        if self.target_year:
            return self.target_year
        return (today or date.today()).year - 1


@dataclass
class YearbookApiSettings:
    enabled: bool = False
    base_url: str = "http://127.0.0.1:8000"
    rule_keys: list[str] = field(default_factory=lambda: ["sum", "ratio", "outlier", "metadata"])
    poll_seconds: float = 3
    timeout_seconds: float = 1800
    delete_report_after: bool = False


@dataclass
class MailSettings:
    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 25
    use_tls: bool = False
    username: str = ""
    password_env: str = "STATPIPE_SMTP_PASSWORD"
    sender: str = "statpipe@example.go.kr"
    admin: list[str] = field(default_factory=list)
    submit_url: str = ""                   # 메일 본문에 넣을 자료 제출 페이지 주소
    hold_domains: list[str] = field(default_factory=lambda: ["example.go.kr", "example.com"])   # 이 도메인 앞 메일은 보내지 않고 보관(가상 주소)

    @property
    def password(self) -> str:
        return os.environ.get(self.password_env, "")


@dataclass
class SeasonSettings:
    """한 시즌(연보 자료 수집 기간) 설정. 마감일이 있어야 D-day와 독촉 메일이 동작한다."""

    deadline: str = ""                     # 예: "2027-01-31"
    reminder_days: list[int] = field(default_factory=lambda: [7, 3, 1])   # 마감 며칠 전에 독촉할지
    daily_summary_without_files: bool = True   # 새 파일이 없어도 시즌 중에는 관리자에게 현황 메일

    def deadline_date(self) -> date | None:
        return date.fromisoformat(self.deadline) if self.deadline else None

    def days_left(self, today: date | None = None) -> int | None:
        deadline = self.deadline_date()
        return (deadline - (today or date.today())).days if deadline else None

    def active(self, today: date | None = None) -> bool:
        left = self.days_left(today)
        return left is not None and left >= 0


@dataclass
class TriggerSettings:
    """자료가 제출되면 바로 정기 실행을 요청하는 방법.
    airflow: 'airflow dags trigger'로 Airflow에 실행을 요청(Airflow 화면에 기록이 남음). 실패하면 direct로.
    direct : 웹페이지가 직접 다섯 단계를 실행. off: 요청하지 않음(새벽 2시에만 처리)."""

    mode: str = "airflow"
    airflow_bin: str = "~/airflow/.venv/bin/airflow"
    airflow_home: str = "~/airflow"
    dag_id: str = "stat_collect_review"
    fallback_direct: bool = True


@dataclass
class WebSettings:
    """자료 제출 웹과 Superset 대시보드를 서로 잇는 주소. 관리자 메뉴의 '대시보드' 링크에 쓴다.
    이 맥에서 127.0.0.1·localhost로 열면 dashboard_local_url, 그 밖(Tailscale 주소 등)은 dashboard_url로 보낸다."""

    dashboard_url: str = ""
    dashboard_local_url: str = ""


@dataclass
class Settings:
    inbox: Path
    runs: Path
    archive: Path
    registry: Path
    database_url: str
    validation: ValidationSettings
    yearbook_api: YearbookApiSettings
    mail: MailSettings
    season: SeasonSettings = field(default_factory=SeasonSettings)
    trigger: TriggerSettings = field(default_factory=TriggerSettings)
    web: WebSettings = field(default_factory=WebSettings)

    def run_dir(self, run_id: str) -> Path:
        return self.runs / run_id


def _resolve(base: Path, value: str) -> Path:
    path = Path(os.path.expandvars(value)).expanduser()
    return path if path.is_absolute() else (base / path)


def _resolve_db_url(base: Path, url: str) -> str:
    # sqlite:///상대경로 는 프로젝트 폴더 기준으로 바꾼다. sqlite:////절대경로 는 그대로 둔다.
    prefix = "sqlite:///"
    if url.startswith(prefix) and not url.startswith(prefix + "/"):
        return prefix + str(_resolve(base, url[len(prefix):]))
    return url


def load_settings(config_path: str | Path | None = None) -> Settings:
    path = Path(config_path or os.environ.get("STATPIPE_CONFIG", DEFAULT_CONFIG)).expanduser().resolve()
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    # config/settings.toml 이면 프로젝트 폴더, 다른 위치면 그 파일이 있는 폴더가 기준이다.
    base = path.parent.parent if path.parent.name == "config" else path.parent
    paths = raw.get("paths", {})
    database = raw.get("database", {})
    database_url = os.environ.get("STATPIPE_DATABASE_URL") or database.get("url", "sqlite:///data/statpipe.db")
    return Settings(
        inbox=_resolve(base, paths.get("inbox", "data/inbox")),
        runs=_resolve(base, paths.get("runs", "data/runs")),
        archive=_resolve(base, paths.get("archive", "data/archive")),
        registry=_resolve(base, paths.get("registry", "config/registry.csv")),
        database_url=_resolve_db_url(base, database_url),
        validation=ValidationSettings(**raw.get("validation", {})),
        yearbook_api=YearbookApiSettings(**raw.get("yearbook_api", {})),
        mail=MailSettings(**raw.get("mail", {})),
        season=SeasonSettings(**raw.get("season", {})),
        trigger=TriggerSettings(**raw.get("trigger", {})),
        web=WebSettings(**raw.get("web", {})),
    )
