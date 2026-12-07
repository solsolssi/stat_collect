"""다섯 단계를 하나씩 또는 한 번에 실행한다.

각 단계는 실행 폴더(data/runs/<run_id>)의 JSON 파일로 결과를 넘긴다.
그래서 Airflow 작업(task) 하나가 단계 하나를 맡고, 실패한 단계만 다시 돌릴 수 있다.

  collect   → collected.json
  transform → tables.json
  validate  → validated.json (+ 검수 프로그램 리포트)
  notify    → 오류목록.csv, 요약.txt, outbox/ 또는 메일 발송
  load      → DB 적재, 원본 보관, result.json
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from statpipe import bulk as bulk_mod
from statpipe import hwpx as hwpx_mod
from statpipe import hwpx_tables
from statpipe import collect as collect_mod
from statpipe import load as load_mod
from statpipe import notify as notify_mod
from statpipe import status as status_mod
from statpipe import transform as transform_mod
from statpipe import validate as validate_mod
from statpipe.config import Settings, load_settings
from statpipe.db import Database
from statpipe.models import KIND_SERIES, STATUS_OK, STATUS_WARNING, CollectedFile, Issue, TableData
from statpipe.registry import Registry
from statpipe.yearbook_client import YearbookApiError, YearbookClient, build_review_workbook

STEPS = ["collect", "transform", "validate", "notify", "load"]


def new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _read(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"앞 단계 결과가 없습니다: {path}. 이전 단계를 먼저 실행하세요.")
    return json.loads(path.read_text(encoding="utf-8"))


class Pipeline:
    def __init__(self, settings: Settings, run_id: str):
        self.settings = settings
        self.run_id = run_id
        self.run_dir = settings.run_dir(run_id)
        self.db = Database(settings.database_url)
        self.db.init_schema()
        self.registry = Registry.load(settings.registry)
        # Superset 등 외부 화면이 DB만 보고도 미제출·마감을 계산할 수 있게 연결표·설정을 함께 넣어 둔다.
        self.db.sync_registry(self.registry.entries)
        self.db.set_settings({"target_year": self.target_year, "deadline": settings.season.deadline})

    @property
    def target_year(self) -> int:
        return self.settings.validation.resolved_target_year()

    # ① 수집
    def collect(self) -> dict[str, Any]:
        files, already = collect_mod.collect(self.settings.inbox, self.run_dir, self.db)
        data = {"files": [f.to_dict() for f in files], "already_processed": already}
        _write(self.run_dir / "collected.json", data)
        return {"new_files": len(files), "already_processed": len(already)}

    def _files(self) -> tuple[list[CollectedFile], list[str]]:
        data = _read(self.run_dir / "collected.json")
        return [CollectedFile(**f) for f in data["files"]], data.get("already_processed", [])

    # ② 변환
    def transform(self) -> dict[str, Any]:
        files, _ = self._files()
        tables: list[TableData] = []
        errors: list[dict[str, str]] = []
        hwpx_stats = self._read_hwpx(files, errors)
        for collected in files:
            try:
                if collected.file_name.lower().endswith(".hwpx"):
                    if collected.file_name in hwpx_stats:
                        tables.extend(hwpx_tables.to_tables(collected, hwpx_stats[collected.file_name], self.registry,
                                                            self.settings.validation.allowed_placeholders, self.target_year))
                    else:
                        raise ValueError(next(e["error"] for e in errors if e["file_name"] == collected.file_name))
                    continue
                tables.extend(transform_mod.transform_file(collected, self.registry, self.settings.validation.allowed_placeholders))
            except Exception as error:  # 깨진 파일 하나가 전체를 멈추지 않게 한다.
                if not any(e["file_name"] == collected.file_name for e in errors):
                    errors.append({"file_name": collected.file_name, "error": str(error)})
                tables.append(TableData(file_name=collected.file_name, file_hash=collected.file_hash, sheet_name="(파일)",
                                        kind="unreadable", note=f"파일을 읽지 못했습니다: {error}"))
        _write(self.run_dir / "tables.json", {"tables": [t.to_dict() for t in tables], "read_errors": errors})
        return {
            "tables": len(tables),
            "series_tables": sum(1 for t in tables if t.kind == KIND_SERIES),
            "unsupported": sum(1 for t in tables if t.kind != KIND_SERIES),
            "read_errors": len(errors),
        }

    def _read_hwpx(self, files: list[CollectedFile], errors: list[dict[str, str]]) -> dict[str, list]:
        """한글 원고를 읽고, 원고의 통계로 연결표를 채운 뒤 연결표를 다시 읽는다."""
        parsed: dict[str, list] = {}
        for collected in files:
            if not collected.file_name.lower().endswith(".hwpx"):
                continue
            try:
                parsed[collected.file_name] = hwpx_mod.parse(Path(collected.work_path).read_bytes())
            except Exception as error:
                errors.append({"file_name": collected.file_name, "error": str(error)})
        if parsed:
            self.registry = hwpx_tables.sync_registry(self.settings.registry, [s for stats in parsed.values() for s in stats])
            self.db.sync_registry(self.registry.entries)
        return parsed

    def _tables(self, name: str = "tables.json") -> list[TableData]:
        return [TableData.from_dict(t) for t in _read(self.run_dir / name)["tables"]]

    # ③ 검증
    def validate(self) -> dict[str, Any]:
        tables = self._tables()
        issues = validate_mod.validate_tables(
            tables,
            registry=self.registry,
            db=self.db,
            target_year=self.target_year,
            growth_threshold=self.settings.validation.growth_threshold,
        )
        external = self._external_review(tables)
        _write(
            self.run_dir / "validated.json",
            {
                "tables": [t.to_dict() for t in tables],
                "issues": [i.to_dict() for i in issues],
                "external": external,
                "target_year": self.target_year,
            },
        )
        return {
            "issues": len(issues),
            "statuses": {s: sum(1 for t in tables if t.status == s) for s in {t.status for t in tables}},
            "external": external,
        }

    def _external_review(self, tables: list[TableData]) -> dict[str, Any] | None:
        api = self.settings.yearbook_api
        if not api.enabled:
            return None
        targets = [t for t in tables if t.yearbook_code and t.status in {STATUS_OK, STATUS_WARNING}]
        if not targets:
            return {"skipped": "검수 프로그램에 보낼 표가 없습니다(기본 검증 통과 표 없음)."}
        client = YearbookClient(api)
        workbook = build_review_workbook(targets, self.registry, self.run_dir / "검수프로그램_입력.xlsx")
        try:
            return client.review(
                workbook,
                year=self.target_year + 1,  # 2025년 자료는 2026 연보에 실린다
                title=f"자동수집 검증 {self.run_id}",
                out_dir=self.run_dir,
            )
        except YearbookApiError as error:
            # 연동 실패는 기록만 하고 파이프라인은 이어간다(기본 검증 결과로 알림·적재).
            return {"error": str(error)}

    def _validated(self) -> tuple[list[TableData], list[Issue], dict | None, int]:
        data = _read(self.run_dir / "validated.json")
        return (
            [TableData.from_dict(t) for t in data["tables"]],
            [Issue.from_dict(i) for i in data["issues"]],
            data.get("external"),
            data.get("target_year", self.target_year),
        )

    # ④ 알림
    def notify(self) -> dict[str, Any]:
        _, already = self._files()
        tables, issues, external, target_year = self._validated()
        stat_rows = status_mod.compute(
            self.db,
            self.registry,
            target_year,
            pending=tables,
            load_on_warning=self.settings.validation.load_on_warning,
            run_id=self.run_id,
        )
        return notify_mod.notify(
            self.run_id,
            self.run_dir,
            tables,
            issues,
            registry=self.registry,
            mail=self.settings.mail,
            skipped_files=already,
            load_on_warning=self.settings.validation.load_on_warning,
            external=external,
            target_year=target_year,
            stat_rows=stat_rows,
            season=self.settings.season,
            instant=self.settings.trigger.mode != "off",
        )

    # ⑤ 적재
    def load(self) -> dict[str, Any]:
        files, _ = self._files()
        tables, issues, external, _ = self._validated()
        result = load_mod.load(
            self.run_id,
            files,
            tables,
            issues,
            db=self.db,
            archive=self.settings.archive,
            load_on_warning=self.settings.validation.load_on_warning,
        )
        bulk_file = None
        try:   # 이번에 적재한 통계의 일괄등록 파일 (실패해도 적재는 그대로)
            bulk_file = bulk_mod.write_for_run(self.db, self.registry, [t["yearbook_code"] for t in result["tables"]], self.run_dir)
        except Exception as error:  # pragma: no cover - 방어용
            bulk_file = f"만들지 못함: {error}"
        summary = {
            "files": len(files),
            "tables": len(tables),
            "loaded_tables": len(result["tables"]),
            "issues": len(issues),
            "external": external,
            "file_results": result["files"],
            "bulk_file": bulk_file,
        }
        self.db.record_run(self.run_id, summary)
        _write(self.run_dir / "result.json", {"summary": summary, **result})
        return summary

    def run_step(self, step: str) -> dict[str, Any]:
        if step not in STEPS:
            raise ValueError(f"알 수 없는 단계: {step} (가능: {', '.join(STEPS)})")
        return getattr(self, step)()

    def run_all(self) -> dict[str, Any]:
        return {step: self.run_step(step) for step in STEPS}


def open_pipeline(config_path: str | None = None, run_id: str | None = None) -> Pipeline:
    return Pipeline(load_settings(config_path), run_id or new_run_id())
