"""④ 알림: 오류 목록·제출 현황을 만들고 관리자와 통계 담당자에게 메일을 보낸다.

- 관리자: 매 실행 요약 + 오류목록.csv + 제출현황.csv (+ 검수 프로그램 리포트)
  새 파일이 없어도 시즌 중(마감일 전)에는 현황 메일을 보낸다.
- 담당자: 자기 통계에 오류 의심·확인 필요가 있을 때, 통계마다 한 통 (그 통계의 결과와 고칠 항목만)
- 담당자 독촉: 마감 N일 전(reminder_days)에 자기 미제출·보류 통계 목록 (현황 화면 버튼으로 아무 때나 보낼 수도 있다)

메일 설정이 꺼져 있으면 실행 폴더의 outbox에 .eml 파일로 남긴다(업무망 시험용).
"""

from __future__ import annotations

import csv
import mimetypes
import smtplib
from collections import defaultdict
from datetime import date
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from statpipe import owners as owners_mod
from statpipe.config import MailSettings, SeasonSettings
from statpipe.models import SEVERITY_ERROR, SEVERITY_ORDER, SEVERITY_WARNING, STATUS_SKIPPED, Issue, TableData
from statpipe.registry import Registry
from statpipe.status import (
    STATE_DONE,
    STATE_DONE_CHECK,
    STATE_HELD,
    STATE_MISSING,
    action_for,
    counts,
    write_csv,
)

CSV_FIELDS = [
    ("severity", "등급"),
    ("file_name", "파일"),
    ("sheet_name", "시트"),
    ("yearbook_code", "연보 표 번호"),
    ("row_no", "행"),
    ("column_name", "항목"),
    ("rule_id", "규칙"),
    ("message", "내용"),
]
LIST_LIMIT = 30


def sort_issues(issues: list[Issue]) -> list[Issue]:
    return sorted(
        issues,
        key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), i.file_name, i.sheet_name, i.row_no or 0, i.column_name),
    )


def write_issue_csv(issues: list[Issue], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: 엑셀에서 바로 열어도 한글이 깨지지 않는다.
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in CSV_FIELDS])
        for issue in sort_issues(issues):
            data = issue.to_dict()
            writer.writerow(["" if data[key] is None else data[key] for key, _ in CSV_FIELDS])
    return path


def planned_action(table: TableData, load_on_warning: bool) -> str:
    action = action_for(table, load_on_warning)
    if action == "보류":
        return "보류(수정 후 재제출)" if table.status != "확인 필요" else "보류(확인 후 재제출)"
    return action


def season_line(season: SeasonSettings | None, today: date | None = None) -> str:
    if not season or not season.deadline:
        return ""
    left = season.days_left(today)
    if left is None:
        return ""
    if left > 0:
        return f"마감 {season.deadline} (D-{left})"
    if left == 0:
        return f"마감 {season.deadline} (오늘 마감)"
    return f"마감 {season.deadline} (마감 {-left}일 지남)"


def status_section(stat_rows: list[dict[str, Any]], season: SeasonSettings | None, today: date | None = None) -> list[str]:
    if not stat_rows:
        return []
    c = counts(stat_rows)
    header = (
        f"제출 현황 (연결표 {len(stat_rows)}개 통계): 완료 {c[STATE_DONE]} · 완료(확인 필요) {c[STATE_DONE_CHECK]}"
        f" · 보류 {c[STATE_HELD]} · 미제출 {c[STATE_MISSING]}"
    )
    line = season_line(season, today)
    lines = ["", header + (f" · {line}" if line else "")]
    for state in (STATE_MISSING, STATE_HELD):
        targets = [r for r in stat_rows if r["state"] == state]
        if not targets:
            continue
        lines.append(f"{state} 통계" + (f" (앞 {LIST_LIMIT}개, 전체는 첨부 제출현황.csv)" if len(targets) > LIST_LIMIT else ""))
        for r in targets[:LIST_LIMIT]:
            owner = f" · {r['owner_email']}" if r["owner_email"] else ""
            lines.append(f"- {r['yearbook_code']} {r['title']}{owner}")
    return lines


def summary_text(run_id: str, tables: list[TableData], issues: list[Issue], *, skipped_files: list[str],
                 load_on_warning: bool, external: dict[str, Any] | None, target_year: int,
                 stat_rows: list[dict[str, Any]] | None = None, season: SeasonSettings | None = None,
                 today: date | None = None) -> str:
    errors = sum(1 for i in issues if i.severity == SEVERITY_ERROR)
    warnings = sum(1 for i in issues if i.severity == SEVERITY_WARNING)
    lines = [
        f"[통계수집·검수] 실행 {run_id} 결과",
        f"기준 최신 연도: {target_year}년" + (f" · {season_line(season, today)}" if season_line(season, today) else ""),
        f"이번 처리 파일 {len({t.file_name for t in tables})}개 · 표(시트) {len(tables)}개 · 오류 의심 {errors}건 · 확인 필요 {warnings}건",
    ]
    if tables:
        lines += ["", "이번에 처리한 표"]
    for table in tables:
        code = table.yearbook_code or "미등록"
        n_err = sum(1 for i in issues if i.file_name == table.file_name and i.sheet_name == table.sheet_name and i.severity == SEVERITY_ERROR)
        n_warn = sum(1 for i in issues if i.file_name == table.file_name and i.sheet_name == table.sheet_name and i.severity == SEVERITY_WARNING)
        lines.append(
            f"- [{table.status}] {code} {table.title} ({table.file_name} / {table.sheet_name})"
            f" → {planned_action(table, load_on_warning)}"
            + (f" · 오류 의심 {n_err} · 확인 필요 {n_warn}" if n_err or n_warn else "")
            + (f" · {table.note}" if table.status == STATUS_SKIPPED and table.note else "")
        )
    if skipped_files:
        lines += ["", "이미 처리한 파일이라 건너뜀: " + ", ".join(skipped_files)]
    if external:
        lines.append("")
        if external.get("error"):
            lines.append(f"검수 프로그램 연동 실패: {external['error']}")
        elif external.get("skipped"):
            lines.append(f"검수 프로그램 연동: {external['skipped']}")
        else:
            lines.append(
                f"검수 프로그램 결과: 연보 ID {external.get('report_id')} · 표 {external.get('tables')}개 · 검수 이슈 {external.get('issues')}건"
                + (" (리포트 첨부)" if external.get("report_path") else "")
            )
    top = [i for i in sort_issues(issues) if i.severity in {SEVERITY_ERROR, SEVERITY_WARNING}][:LIST_LIMIT]
    if top:
        lines += ["", "주요 검증 항목 (전체는 첨부 오류목록.csv)"]
        for issue in top:
            where = " ".join(part for part in [issue.yearbook_code, f"{issue.row_no}행" if issue.row_no else "", issue.column_name] if part)
            lines.append(f"- [{issue.severity}] {where}: {issue.message}")
    lines += status_section(stat_rows or [], season, today)
    return "\n".join(lines) + "\n"


def compose(subject: str, body: str, *, sender: str, recipients: list[str], attachments: list[Path]) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message.set_content(body)
    for path in attachments:
        if not path or not path.exists():
            continue
        ctype, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        message.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    return message


def deliver(messages: list[EmailMessage], settings: MailSettings, outbox: Path) -> dict[str, Any]:
    """메일을 보낸다. 메일이 꺼져 있으면 모두 outbox에 .eml로 남긴다.
    가상 주소(hold_domains, 예: @example.go.kr) 앞 메일은 보내지 않고 outbox에 남긴다(실제 명단으로 바꾸기 전 안전장치)."""
    if not messages:
        return {"sent": 0, "saved_to_outbox": 0}
    if not settings.enabled or not settings.smtp_host:
        _save(messages, outbox)
        return {"sent": 0, "saved_to_outbox": len(messages), "outbox": str(outbox)}
    sendable, held = [], []
    for message in messages:
        recipients = [a.strip() for a in str(message["To"] or "").split(",") if a.strip()]
        real = [a for a in recipients if not owners_mod.is_fake(a, settings.hold_domains)]
        if len(real) == len(recipients):
            sendable.append(message)
            continue
        held.append(message)
        if real:   # 실제 주소가 섞여 있으면 그 사람에게만 보낸다
            sendable.append(_clone_with_to(message, real))
    if sendable:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=60) as smtp:
            if settings.use_tls:
                smtp.starttls()
            if settings.username:
                smtp.login(settings.username, settings.password)
            for message in sendable:
                smtp.send_message(message)
    if held:
        _save(held, outbox / "가상주소_보관")
    result: dict[str, Any] = {"sent": len(sendable), "saved_to_outbox": 0}
    if held:
        result["held_fake_address"] = len(held)
        result["outbox"] = str(outbox / "가상주소_보관")
    return result


def _save(messages: list[EmailMessage], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    start = len(list(folder.glob("*.eml")))
    for index, message in enumerate(messages, start=start + 1):
        (folder / f"{index:02d}.eml").write_bytes(bytes(message))


def _clone_with_to(message: EmailMessage, recipients: list[str]) -> EmailMessage:
    import copy as copy_mod
    clone = copy_mod.deepcopy(message)
    del clone["To"]
    clone["To"] = ", ".join(recipients)
    return clone


def reminder_messages(stat_rows: list[dict[str, Any]], *, mail: MailSettings, season: SeasonSettings,
                      run_id: str, today: date | None = None, instant: bool = False) -> list[EmailMessage]:
    """정기 실행용: 마감 N일 전(reminder_days)에만 독촉한다."""
    left = season.days_left(today)
    if left is None or left not in season.reminder_days:
        return []
    return owner_reminders(stat_rows, mail=mail, season=season, today=today, instant=instant)


def _stat_line(row: dict[str, Any]) -> str:
    line = f"- {row['yearbook_code']} {row['title']}"
    sheet = row.get("sheet_name") or ""
    if sheet and sheet.strip() != str(row["title"]).strip():   # 통계명과 다를 때만 시트 이름을 적는다
        line += f" (엑셀 시트 이름: {sheet})"
    return line


def owner_reminders(stat_rows: list[dict[str, Any]], *, mail: MailSettings, season: SeasonSettings,
                    today: date | None = None, instant: bool = False) -> list[EmailMessage]:
    """미제출·보류 통계가 있는 담당자마다 독촉 메일 한 통, 그 담당자의 통계만 담는다.
    화면의 '독촉 메일 보내기' 버튼도 이걸 쓴다. instant: 제출하면 바로 처리하는 설정([trigger] mode가 off가 아님)."""
    left = season.days_left(today)
    by_owner = reminder_targets(stat_rows)
    messages = []
    for owner, rows in by_owner.items():
        missing = [r for r in rows if r["state"] == STATE_MISSING]
        held = [r for r in rows if r["state"] == STATE_HELD]
        counts_text = " · ".join(part for part in [f"미제출 {len(missing)}건" if missing else "",
                                                   f"보류 {len(held)}건" if held else ""] if part)
        if left is not None and left > 0:
            head = f"통계연보 자료 제출 마감이 {season.deadline}(D-{left})입니다. 아래 통계의 제출 또는 수정을 부탁드립니다."
            subject = f"[통계수집·검수] 제출 마감 D-{left} 안내 ({counts_text})"
        elif left == 0:
            head = f"통계연보 자료 제출 마감이 오늘({season.deadline})입니다. 아래 통계의 제출 또는 수정을 부탁드립니다."
            subject = f"[통계수집·검수] 오늘 제출 마감 안내 ({counts_text})"
        elif left is not None:
            head = f"통계연보 자료 제출 마감({season.deadline})이 {-left}일 지났습니다. 아래 통계를 아직 받지 못했습니다."
            subject = f"[통계수집·검수] 제출 마감 경과 안내 ({counts_text})"
        else:
            head = "통계연보 자료 제출을 요청드립니다. 아래 통계의 제출 또는 수정을 부탁드립니다."
            subject = f"[통계수집·검수] 자료 제출 요청 ({counts_text})"

        name = next((r.get("owner_name") for r in rows if r.get("owner_name")), "")
        body = [f"{name}님,", ""] if name else []
        body += [head, ""]
        if missing:
            body.append(f"아직 제출하지 않은 통계 ({len(missing)}건)")
            body += [_stat_line(r) for r in missing]
            body.append("")
        if held:
            body.append(f"고쳐서 다시 내야 하는 통계 ({len(held)}건)")
            for r in held:
                errors = r.get("last_errors")
                detail = f"오류 의심 {errors}건" if errors else "오류 의심 항목"
                when = f", {r['last_processed_at']} 처리" if r.get("last_processed_at") and r["last_processed_at"] != "(이번 실행)" else ""
                body.append(f"{_stat_line(r)} — {detail}으로 보류{when}")
            body += ["  보류된 통계의 고칠 항목은 앞서 보낸 검증 결과 메일과 첨부 파일에 있습니다.", ""]
        body.append("제출 방법")
        if mail.submit_url:
            body.append(f"- 자료 제출 페이지: {mail.submit_url}")
        body += ["- 엑셀(.xlsx): 시트 이름을 위 목록과 같게 두면 자동으로 인식됩니다.",
                 "- 한글 원고(.hwpx): 담당 통계 페이지 원고를 그대로 올리면 됩니다. 한글(.hwp)은 HWPX로 저장해 올려 주세요.",
                 ""]
        if instant:
            body.append("제출하면 바로 검증·적재가 시작되고, 결과는 메일로 알려 드립니다.")
        else:
            body.append("제출한 자료는 매일 새벽 2시에 검증·적재되고, 결과는 메일로 알려 드립니다.")
        messages.append(compose(subject, "\n".join(body) + "\n", sender=mail.sender, recipients=[owner], attachments=[]))
    return messages


def _safe_file_part(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in text).strip("_") or "통계"


def statistic_check_messages(tables: list[TableData], issues: list[Issue], *, registry: Registry, mail: MailSettings,
                             run_dir: Path, load_on_warning: bool, target_year: int) -> list[EmailMessage]:
    """담당자에게 보내는 검증 결과 메일. 통계(제출 파일의 시트) 하나에 한 통, 그 통계의 결과와 고칠 항목만 담는다.
    관리자용 실행 요약(실행 ID, 처리 파일 수, 다른 통계)은 넣지 않는다."""
    grouped: dict[tuple[str, str, str], list[Issue]] = defaultdict(list)
    for issue in issues:
        if issue.severity not in {SEVERITY_ERROR, SEVERITY_WARNING}:
            continue
        entry = registry.find(issue.sheet_name)
        if entry and entry.owner_email:
            grouped[(entry.owner_email, issue.file_name, issue.sheet_name)].append(issue)

    messages = []
    for (owner, file_name, sheet_name), stat_issues in grouped.items():
        entry = registry.find(sheet_name)
        table = next((t for t in tables if t.file_name == file_name and t.sheet_name == sheet_name), None)
        code = entry.yearbook_code or (table.yearbook_code if table else "")
        title = entry.title or (table.title if table else "") or sheet_name
        errors = sum(1 for i in stat_issues if i.severity == SEVERITY_ERROR)
        warnings = len(stat_issues) - errors
        held = bool(table) and action_for(table, load_on_warning) == "보류"

        if errors:
            subject = f"[통계수집·검수] {code} {title} 수정 요청 (오류 의심 {errors}건)"
        else:
            subject = f"[통계수집·검수] {code} {title} 확인 요청 (확인 필요 {warnings}건)"
        counts_text = " · ".join(part for part in [f"오류 의심 {errors}건" if errors else "",
                                                   f"확인 필요 {warnings}건" if warnings else ""] if part)
        result = ("적재하지 않고 보류했습니다" if held else "적재했습니다") if table else "처리 결과를 확인하지 못했습니다"

        body = []
        if entry.owner_name:
            body += [f"{entry.owner_name}님,", ""]
        body += [
            f"제출하신 「{title}」 자료를 검증한 결과를 알려 드립니다.",
            "",
            f"통계: {code} {title}",
            f"기준 최신 연도: {target_year}년",
            f"제출 파일: {file_name} (시트: {sheet_name})",
            f"처리 결과: {result}",
            "",
            f"확인할 항목 ({counts_text})" + (f", 앞 {LIST_LIMIT}건만 적었습니다. 전체는 첨부 파일을 보세요." if len(stat_issues) > LIST_LIMIT else ""),
        ]
        for issue in sort_issues(stat_issues)[:LIST_LIMIT]:
            where = " ".join(part for part in [f"{issue.row_no}행" if issue.row_no else "", issue.column_name] if part)
            body.append(f"- [{issue.severity}] " + (f"{where}: " if where else "") + issue.message)
        body.append("")
        if errors or held:
            body.append("위 항목을 고친 파일을 다시 제출해 주세요. 고친 자료가 들어오기 전까지 이 통계는 적재되지 않습니다.")
        else:
            body.append("값이 맞다면 따로 하실 일은 없습니다. 틀린 값이 있으면 고친 파일을 다시 제출해 주세요.")
        if mail.submit_url:
            body.append(f"자료 제출 페이지: {mail.submit_url}")

        csv_name = f"{_safe_file_part(code or sheet_name)}_{_safe_file_part(title)}_검증항목.csv"
        stat_csv = write_issue_csv(stat_issues, run_dir / "담당자별" / _safe_file_part(owner.split("@")[0]) / csv_name)
        messages.append(compose(subject, "\n".join(body) + "\n", sender=mail.sender, recipients=[owner],
                                attachments=[stat_csv]))
    return messages


def reminder_targets(stat_rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_owner: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in stat_rows:
        if row["state"] in {STATE_MISSING, STATE_HELD} and row["owner_email"]:
            by_owner[row["owner_email"]].append(row)
    return dict(by_owner)


def notify(run_id: str, run_dir: Path, tables: list[TableData], issues: list[Issue], *, registry: Registry,
           mail: MailSettings, skipped_files: list[str], load_on_warning: bool,
           external: dict[str, Any] | None, target_year: int, stat_rows: list[dict[str, Any]] | None = None,
           season: SeasonSettings | None = None, today: date | None = None, instant: bool = False) -> dict[str, Any]:
    season = season or SeasonSettings()
    stat_rows = stat_rows or []
    csv_path = write_issue_csv(issues, run_dir / "오류목록.csv")
    status_csv = write_csv(stat_rows, run_dir / "제출현황.csv")
    summary = summary_text(run_id, tables, issues, skipped_files=skipped_files, load_on_warning=load_on_warning,
                           external=external, target_year=target_year, stat_rows=stat_rows, season=season, today=today)
    (run_dir / "요약.txt").write_text(summary, encoding="utf-8")
    report = Path(external["report_path"]) if external and external.get("report_path") else None

    messages: list[EmailMessage] = []
    has_news = bool(tables or skipped_files)
    send_admin = has_news or (season.daily_summary_without_files and season.active(today)
                              and any(r["state"] in {STATE_MISSING, STATE_HELD} for r in stat_rows))
    if mail.admin and send_admin:
        errors = sum(1 for i in issues if i.severity == SEVERITY_ERROR)
        missing = sum(1 for r in stat_rows if r["state"] == STATE_MISSING)
        subject = f"[통계수집·검수] {run_id} 결과 - 오류 의심 {errors}건 · 미제출 {missing}건"
        line = season_line(season, today)
        if line:
            subject += f" · {line}"
        messages.append(compose(subject, summary, sender=mail.sender, recipients=mail.admin,
                                attachments=[csv_path, status_csv] + ([report] if report else [])))

    # 통계 담당자: 이번 제출에서 오류 의심·확인 필요가 나온 통계마다 한 통 (그 통계 내용만)
    messages += statistic_check_messages(tables, issues, registry=registry, mail=mail, run_dir=run_dir,
                                         load_on_warning=load_on_warning, target_year=target_year)

    reminders = reminder_messages(stat_rows, mail=mail, season=season, run_id=run_id, today=today, instant=instant)
    messages += reminders

    delivery = deliver(messages, mail, run_dir / "outbox")
    result = {"messages": len(messages), "reminders": len(reminders), **delivery}
    if not messages:
        result["note"] = "보낼 알림이 없습니다(새 파일 없음, 시즌 밖이거나 미제출 없음)."
    return result
