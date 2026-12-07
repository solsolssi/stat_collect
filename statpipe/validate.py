"""③ 검증: 시트1형 표에 기본 규칙을 돌린다.

규칙 번호 | 내용 | 등급
R01 머리글 빈 칸·중복 항목            오류 의심
R02 기준년도가 네 자리 연도가 아님      오류 의심
R03 같은 기준년도가 두 번 나옴         오류 의심
R04 숫자가 아닌 값                    오류 의심
R05 빈 칸                            확인 필요
R06 음수                             확인 필요
R07 최신 연도 자료 없음 / 기대보다 앞섬  오류 의심 / 확인 필요
R08 전년 대비 증감률이 기준 초과        확인 필요
R09 이미 적재된 과거 값이 바뀜          확인 필요
R10 항목(열) 구성이 지난번과 다름       확인 필요
R11 연결표의 합계 규칙 불일치           오류 의심
R12 연결표에 없는 시트                 확인 필요 (적재 안 함)
R13 엑셀 파일을 열 수 없음              오류 의심
R00 시트2형 등 이번 범위 밖 시트        참고 (적재 안 함)

숫자 검수(합계·비율·증감률·이상치·메타정보)는 검수 보조 프로그램에도 맡길 수 있다(yearbook_client).
"""

from __future__ import annotations

import re
from collections import Counter

from statpipe.db import Database
from statpipe.models import (
    KIND_SERIES,
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_SKIPPED,
    STATUS_WARNING,
    Issue,
    TableData,
)
from statpipe.registry import Registry


def fmt(number: float | None) -> str:
    if number is None:
        return "-"
    return f"{int(number):,}" if float(number).is_integer() else f"{number:,.2f}"


class TableValidator:
    def __init__(self, table: TableData, *, registry: Registry, db: Database, target_year: int, growth_threshold: float):
        self.table = table
        self.entry = registry.find(table.sheet_name)
        self.db = db
        self.target_year = target_year
        self.threshold = (
            self.entry.growth_threshold
            if self.entry and self.entry.growth_threshold is not None
            else growth_threshold
        )
        self.issues: list[Issue] = []

    def add(self, rule_id: str, severity: str, message: str, row_no: int | None = None, column: str = "") -> None:
        self.issues.append(
            Issue(
                file_name=self.table.file_name,
                sheet_name=self.table.sheet_name,
                yearbook_code=self.table.yearbook_code,
                rule_id=rule_id,
                severity=severity,
                message=message,
                row_no=row_no,
                column_name=column,
            )
        )

    def run(self) -> list[Issue]:
        table = self.table
        if table.kind == "unreadable":
            self.add("R13", SEVERITY_ERROR, table.note or "파일을 읽지 못했습니다.")
            table.status = STATUS_ERROR
            return self.issues
        if table.kind != KIND_SERIES:
            self.add("R00", SEVERITY_INFO, f"이번 범위 밖이라 건너뜀: {table.note}")
            table.status = STATUS_SKIPPED
            return self.issues
        if self.entry is None:
            self.add("R12", SEVERITY_WARNING, "연결표(registry.csv)에 없는 시트라 적재하지 않습니다. 연보 표 번호를 등록하세요.")
        self.check_header()
        self.check_periods()
        self.check_cells()
        self.check_latest_year()
        self.check_growth()
        if self.entry is not None:
            self.check_against_db()
            self.check_total_rules()
        severities = {issue.severity for issue in self.issues}
        if self.entry is None:
            table.status = STATUS_SKIPPED
        elif SEVERITY_ERROR in severities:
            table.status = STATUS_ERROR
        elif SEVERITY_WARNING in severities:
            table.status = STATUS_WARNING
        else:
            table.status = STATUS_OK
        return self.issues

    # ---- 규칙 -------------------------------------------------------------
    def check_header(self) -> None:
        columns = self.table.columns
        for index, name in enumerate(columns, start=2):
            if not name:
                self.add("R01", SEVERITY_ERROR, f"{index}번째 열 머리글이 비어 있습니다.")
        for name, count in Counter(c for c in columns if c).items():
            if count > 1:
                self.add("R01", SEVERITY_ERROR, f"항목 '{name}'이(가) {count}번 나옵니다.", column=name)

    def check_periods(self) -> None:
        counts = Counter(row["period"] for row in self.table.rows)
        for row in self.table.rows:
            period = row["period"]
            if not re.fullmatch(r"\d{4}", period):
                self.add("R02", SEVERITY_ERROR, f"기준년도 '{period}'이(가) 네 자리 연도가 아닙니다.", row["row_no"])
            elif counts[period] > 1:
                self.add("R03", SEVERITY_ERROR, f"기준년도 {period}이(가) {counts[period]}번 나옵니다.", row["row_no"])

    def check_cells(self) -> None:
        for row in self.table.rows:
            for column, cell in row["values"].items():
                if cell["kind"] == "text":
                    self.add("R04", SEVERITY_ERROR, f"숫자가 아닌 값 '{cell['text']}'", row["row_no"], column)
                elif cell["kind"] == "blank":
                    self.add("R05", SEVERITY_WARNING, "빈 칸입니다.", row["row_no"], column)
                elif cell["kind"] == "number" and cell["num"] < 0:
                    self.add("R06", SEVERITY_WARNING, f"음수 {fmt(cell['num'])}", row["row_no"], column)

    def year_rows(self) -> dict[int, dict]:
        result: dict[int, dict] = {}
        for row in self.table.rows:
            if re.fullmatch(r"\d{4}", row["period"]):
                result.setdefault(int(row["period"]), row)
        return result

    def check_latest_year(self) -> None:
        years = self.year_rows()
        if not years:
            self.add("R07", SEVERITY_ERROR, "연도 자료가 한 줄도 없습니다.")
            return
        latest = max(years)
        if latest < self.target_year:
            self.add("R07", SEVERITY_ERROR, f"최신 연도 {self.target_year}년 자료가 없습니다(마지막 {latest}년).")
        elif latest > self.target_year:
            self.add("R07", SEVERITY_WARNING, f"기대한 최신 연도({self.target_year}년)보다 앞선 {latest}년 자료가 있습니다.", years[latest]["row_no"])

    def check_growth(self) -> None:
        years = self.year_rows()
        if len(years) < 2:
            return
        latest = max(years)
        previous = latest - 1 if latest - 1 in years else max(y for y in years if y < latest)
        current_row, previous_row = years[latest], years[previous]
        for column in self.table.columns:
            cur = current_row["values"].get(column, {})
            prev = previous_row["values"].get(column, {})
            if cur.get("kind") != "number" or prev.get("kind") != "number":
                continue
            cur_num, prev_num = cur["num"], prev["num"]
            if prev_num == 0:
                if cur_num != 0:
                    self.add("R08", SEVERITY_WARNING, f"{previous}년 0 → {latest}년 {fmt(cur_num)} (전년 값이 0)", current_row["row_no"], column)
                continue
            rate = (cur_num - prev_num) / abs(prev_num)
            if abs(rate) > self.threshold:
                self.add(
                    "R08",
                    SEVERITY_WARNING,
                    f"전년 대비 {rate:+.1%} ({previous}년 {fmt(prev_num)} → {latest}년 {fmt(cur_num)}, 기준 ±{self.threshold:.0%})",
                    current_row["row_no"],
                    column,
                )

    def check_against_db(self) -> None:
        code = self.table.yearbook_code
        previous_columns = self.db.structure(code)
        if previous_columns is not None and previous_columns != self.table.columns:
            added = [c for c in self.table.columns if c not in previous_columns]
            removed = [c for c in previous_columns if c not in self.table.columns]
            detail = []
            if added:
                detail.append("추가: " + ", ".join(added))
            if removed:
                detail.append("삭제: " + ", ".join(removed))
            if not detail:
                detail.append("순서 변경")
            self.add("R10", SEVERITY_WARNING, "항목 구성이 지난번 적재와 다릅니다(" + " / ".join(detail) + ").")
        stored = self.db.observations(code)
        if not stored:
            return
        for row in self.table.rows:
            for column, cell in row["values"].items():
                old = stored.get((row["period"], column))
                if old is None or cell["kind"] == "blank" or old == cell["text"]:
                    continue
                self.add("R09", SEVERITY_WARNING, f"이미 적재된 {row['period']}년 값이 바뀌었습니다: {old} → {cell['text']}", row["row_no"], column)

    def check_total_rules(self) -> None:
        rules = [r.strip() for r in (self.entry.total_rule or "").split(";") if r.strip()]
        for rule in rules:
            if "=" not in rule:
                self.add("R11", SEVERITY_ERROR, f"합계 규칙 형식이 잘못됐습니다: '{rule}' (예: 계=부+처)")
                continue
            total_name, parts_text = (part.strip() for part in rule.split("=", 1))
            parts = [p.strip() for p in parts_text.split("+") if p.strip()]
            missing = [name for name in [total_name, *parts] if name not in self.table.columns]
            if missing:
                self.add("R11", SEVERITY_ERROR, f"합계 규칙 '{rule}'의 항목이 표에 없습니다: {', '.join(missing)}")
                continue
            for row in self.table.rows:
                total = row["values"][total_name]
                cells = [row["values"][p] for p in parts]
                if total["kind"] != "number" or any(c["kind"] not in {"number", "placeholder"} for c in cells):
                    continue
                numbers = [total["num"], *(c["num"] or 0.0 for c in cells)]
                tolerance = 0.5 if all(float(n).is_integer() for n in numbers) else 0.051
                expected = sum(numbers[1:])
                if abs(total["num"] - expected) > tolerance:
                    self.add(
                        "R11",
                        SEVERITY_ERROR,
                        f"{total_name} {fmt(total['num'])} ≠ {' + '.join(parts)} = {fmt(expected)}",
                        row["row_no"],
                        total_name,
                    )


def validate_tables(tables: list[TableData], *, registry: Registry, db: Database, target_year: int, growth_threshold: float) -> list[Issue]:
    issues: list[Issue] = []
    codes = Counter(t.yearbook_code for t in tables if t.kind == KIND_SERIES and t.yearbook_code)
    for table in tables:
        validator = TableValidator(table, registry=registry, db=db, target_year=target_year, growth_threshold=growth_threshold)
        issues.extend(validator.run())
        if table.yearbook_code and codes[table.yearbook_code] > 1 and table.kind == KIND_SERIES:
            issues.append(
                Issue(table.file_name, table.sheet_name, table.yearbook_code, "R03", SEVERITY_ERROR,
                      f"이번 실행에 같은 연보 표({table.yearbook_code})가 여러 파일·시트로 들어왔습니다.")
            )
            table.status = STATUS_ERROR
    return issues
