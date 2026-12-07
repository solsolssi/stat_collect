"""현황 확인 + 자료 제출 웹페이지.

추가 설치 없이 파이썬 표준 라이브러리만으로 돈다. 업무망 PC에서
  python -m statpipe web                 → http://127.0.0.1:8050
  python -m statpipe web --host 0.0.0.0  → 같은 망의 다른 PC에서도 접속 (로그인 기능 없음에 유의)

화면
  /                 통계별 제출 현황 (미제출·보류·완료, 마감 D-day)
  /runs             실행 목록
  /runs/<실행ID>     실행 상세: 요약, 표별 결과, 검증 항목, 내려받기
  /stat/<표번호>      통계 상세: 적재된 값, 수정 이력, 처리 이력, 최근 검증 항목
  /status.csv       제출 현황 CSV
  /submit           자료 제출: 엑셀 업로드 → 제출 폴더 저장 → 즉시 미리 검증 (적재는 정기 실행 때)
  /remind           (관리자) 미제출·보류 담당자에게 지금 독촉 메일 보내기 — 미리보기 후 발송
  /export           (관리자) 통합개방관리시스템 일괄등록 파일 + 업로드 순서표 내려받기
                    한글 원고(.hwpx) + 시스템에서 내려받은 파일(.xls/.xlsx) → 올해 행을 덧붙인 업로드 파일
  /login, /logout   계정이 하나라도 있으면 모든 화면에 로그인이 필요하다 (계정: python -m statpipe add-user)
"""

from __future__ import annotations

import html
import io
import json
import re
import threading
import urllib.parse
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from statpipe import bulk as bulk_mod
from statpipe import notify as notify_mod
from statpipe import owners as owners_mod
from statpipe import status as status_mod
from statpipe.config import Settings, load_settings
from statpipe.db import Database
from statpipe.notify import season_line
from statpipe.registry import Registry
from statpipe import submit as submit_mod
from statpipe import trigger as trigger_mod
from statpipe import hwpx as hwpx_mod
from statpipe import upload as upload_mod

RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
DOWNLOAD_SUFFIXES = {".csv", ".txt", ".zip", ".xlsx", ".json"}
STATE_CLASS = {
    status_mod.STATE_MISSING: "missing",
    status_mod.STATE_HELD: "held",
    status_mod.STATE_DONE_CHECK: "check",
    status_mod.STATE_DONE: "done",
    "오류 의심": "held",
    "확인 필요": "check",
    "정상": "done",
    "건너뜀": "muted",
    "참고": "muted",
    "적재": "done",
    "보류": "held",
    "적재 안 함": "muted",
    "일부 적재": "check",
}

FONT_LINK = ('<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/'
             'pretendardvariable-dynamic-subset.min.css">')

# 색·간격은 디자인 시스템(Stat Collect)의 토큰과 같은 이름을 쓴다. 바깥 CDN이 막혀 있으면 설치된 글꼴로 대신 보인다.
EXT_ICON = ('<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 17 17 7M8 7h9v9"/></svg>')

CSS = """
:root{--canvas:#f6f7f9;--surface:#fff;--sunken:#f2f3f5;--text:#1f2328;--text-2:#4a5059;--text-muted:#5f6670;--text-faint:#707070;
--border:#e3e5e8;--border-subtle:#eef0f2;--border-strong:#d0d4d9;--border-input:#8a94a0;--accent:#0b57d0;--accent-hover:#0947ad;
--danger:#c62828;--danger-hover:#a51f1f;--held:#d46b08;--check:#c99400;--done:#2e7d32;--idle:#b8bec6;
--ok-text:#2e7d32;--err-text:#c62828;--r-control:8px;--r-panel:12px}
*{box-sizing:border-box}
body{margin:0;font-family:"Pretendard Variable","Pretendard","Apple SD Gothic Neo","Malgun Gothic",sans-serif;color:var(--text);
background:var(--canvas);font-size:14px;line-height:1.5;word-break:keep-all;overflow-wrap:anywhere}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline;text-underline-offset:3px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
header{background:var(--surface);border-bottom:1px solid var(--border);height:56px;padding:0 32px;display:flex;gap:32px;align-items:center}
header .brand{font-size:16px;font-weight:700;color:var(--text);white-space:nowrap;flex:none}
header nav{display:flex;gap:4px;height:100%;min-width:0;overflow-x:auto;scrollbar-width:none}header nav::-webkit-scrollbar{display:none}
header nav a{display:flex;align-items:center;padding:0 12px;white-space:nowrap;flex:none;color:var(--text-2);border-bottom:2px solid transparent;margin-bottom:-1px}
header nav a:hover{color:var(--text);text-decoration:none}header nav a.ext{gap:4px;margin-left:8px;color:var(--text-muted)}header nav a.on{color:var(--text);font-weight:600;border-bottom-color:var(--text)}
main{padding:32px;max-width:1440px}
h1{font-size:22px;font-weight:700;line-height:1.3;margin:0 0 4px}h2{font-size:16px;font-weight:700;margin:40px 0 12px}
.sub{color:var(--text-muted);margin-bottom:24px}
.page-head{display:flex;gap:24px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;margin-bottom:24px}
.page-head .sub{margin-bottom:0}.page-head .actions{justify-content:flex-end}
.table-wrap{overflow-x:auto;background:var(--surface);border:1px solid var(--border);border-radius:var(--r-panel)}
table{border-collapse:separate;border-spacing:0;width:max-content;min-width:100%}
td{max-width:320px}td:has(.badge),td.num{white-space:nowrap}
th,td{padding:10px 12px;border-bottom:1px solid var(--border-subtle);text-align:left;vertical-align:top}
tbody tr:last-child td{border-bottom:0}tbody tr:hover td{background:#fafbfc}
th{background:var(--sunken);font-weight:600;color:var(--text-2);white-space:nowrap;font-size:13px}th.num{text-align:right}
td.num{text-align:right;font-variant-numeric:tabular-nums}td a{color:var(--text);text-decoration:underline;text-decoration-color:var(--border-strong);text-underline-offset:3px}
td a:hover{color:var(--accent);text-decoration-color:currentColor}
td .who-mail{display:block;color:var(--text-faint);font-size:12px}
.badge{display:inline-flex;align-items:center;gap:8px;color:var(--text);white-space:nowrap}
.badge::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--idle);flex:none}
.badge.missing::before{background:var(--danger)}.badge.held::before{background:var(--held)}
.badge.check::before{background:var(--check)}.badge.done::before{background:var(--done)}.badge.muted{color:var(--text-muted)}
.progress{background:var(--surface);border:1px solid var(--border);border-radius:var(--r-panel);padding:24px;margin-bottom:24px}
.progress .head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:16px}
.progress .big{font-size:32px;font-weight:700;line-height:1;font-variant-numeric:tabular-nums}
.progress .of{color:var(--text-muted)}.progress .dday{margin-left:auto;font-weight:600;font-variant-numeric:tabular-nums}
.progress .dday.late{color:var(--danger)}.progress .dday.none{font-weight:400;color:var(--text-muted)}
.bar{display:flex;height:12px;border-radius:6px;overflow:hidden;background:var(--border-subtle);gap:2px}
.bar a{display:block;height:100%;min-width:4px}.bar a:hover{opacity:.85}
.bar .missing{background:var(--danger)}.bar .held{background:var(--held)}.bar .check{background:var(--check)}.bar .done{background:var(--done)}
.legend{display:flex;flex-wrap:wrap;gap:4px 8px;margin-top:16px}
.legend a{display:inline-flex;align-items:center;gap:8px;padding:4px 12px;border-radius:var(--r-control);color:var(--text-2)}
.legend a b{color:var(--text);font-variant-numeric:tabular-nums}.legend a:hover{background:var(--sunken);text-decoration:none}
.legend a.on{background:var(--sunken);box-shadow:inset 0 0 0 1px var(--border-strong);color:var(--text)}
.legend a.zero{color:var(--text-faint)}.legend a.zero b{color:var(--text-faint);font-weight:400}
.legend a .badge{gap:0}.legend a .badge::before{margin-right:0}
.schedule{display:flex;gap:8px;align-items:flex-start;color:var(--text-muted);margin:0 0 24px}
.schedule svg{flex:none;margin-top:2px}.schedule .cfg{color:var(--text-faint)}
pre{background:var(--surface);border:1px solid var(--border);border-radius:var(--r-panel);padding:16px;white-space:pre-wrap;font-family:inherit;line-height:1.6}
.dl a{margin-right:16px}
.empty{color:var(--text-muted);padding:24px;background:var(--surface);border:1px dashed var(--border-strong);border-radius:var(--r-panel)}
.muted{color:var(--text-faint)}.who{margin-left:auto;color:var(--text-muted);white-space:nowrap;flex:none}
.box{background:var(--surface);border:1px solid var(--border);border-radius:var(--r-panel);padding:20px 24px;margin:16px 0}
.box.hint{background:#f4f8ff;border-color:#d6e4ff}.box.notice{background:#fffbea;border-color:#f3e2a1}
.box p:last-child{margin-bottom:0}
.form-row,.actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
input[type=text],input[type=password]{height:36px;padding:0 12px;border:1px solid var(--border-input);border-radius:var(--r-control);font:inherit;width:260px;background:var(--surface)}
input[type=text]:focus,input[type=password]:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px rgba(11,87,208,.18)}
input[type=file]{padding:8px;border:1px dashed var(--border-input);border-radius:var(--r-control);background:var(--sunken);font:inherit;color:var(--text-muted)}
input[type=file]::file-selector-button{font:inherit;height:28px;padding:0 12px;margin-right:12px;border:1px solid var(--border-strong);
border-radius:6px;background:var(--surface);color:var(--text);cursor:pointer}
button,a.btn{display:inline-flex;align-items:center;height:36px;padding:0 16px;border:0;border-radius:var(--r-control);font:inherit;
font-weight:600;background:var(--accent);color:#fff;cursor:pointer;transition:background-color .15s ease-out}
button:hover,a.btn:hover{background:var(--accent-hover);text-decoration:none}
a.btn.light{background:var(--surface);color:var(--text);box-shadow:inset 0 0 0 1px var(--border-strong)}
a.btn.light:hover{background:var(--sunken)}
button.warn{background:var(--danger)}button.warn:hover{background:var(--danger-hover)}
.err{color:var(--err-text);font-weight:600}.ok{color:var(--ok-text);font-weight:600}
.login{max-width:360px;margin:64px auto}.login label{display:block;font-weight:600;margin-top:12px}
.login input{width:100%;margin:4px 0 4px}.login button{margin-top:16px;width:100%;justify-content:center}

@media (max-width:960px){header{padding:0 16px;gap:16px}header nav a{padding:0 8px}main{padding:24px 16px}.who .who-name{display:none}}
"""

CLOCK_ICON = ('<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" '
              'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/>'
              '<path d="M12 6v6l4 2"/></svg>')


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def badge(text: str) -> str:
    return f'<span class="badge {STATE_CLASS.get(text, "muted")}">{esc(text)}</span>'


def table_html(headers: list[str], rows: list[list[str]], numeric: set[int] | None = None) -> str:
    if not rows:
        return '<div class="empty">표시할 내용이 없습니다.</div>'
    numeric = numeric or set()
    head = "".join(f'<th class="num">{esc(h)}</th>' if i in numeric else f"<th>{esc(h)}</th>" for i, h in enumerate(headers))
    body = "".join(
        "<tr>" + "".join(f'<td class="num">{c}</td>' if i in numeric else f"<td>{c}</td>" for i, c in enumerate(row)) + "</tr>"
        for row in rows
    )
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


_request = threading.local()


def is_admin(user: dict | None) -> bool:
    """계정이 하나도 없는 로컬 모드(user None)는 관리자로 본다. 계정이 있으면 로그인이 강제된다."""
    return user is None or bool(user.get("is_admin"))


def schedule_notice(settings: Settings, admin: bool) -> str:
    season = settings.season
    if season.deadline:
        days = "·".join(str(d) for d in season.reminder_days)
        reminder = f"마감({esc(season.deadline)}) {days}일 전에는 미제출 담당자에게 독촉 메일이 자동으로 나갑니다."
    else:
        reminder = ("마감일이 없어 자동 독촉은 꺼져 있습니다 (settings.toml [season] deadline)."
                    if admin else "")
    instant = "자료를 내면 바로 검증·적재합니다. " if settings.trigger.mode != "off" else ""
    text = f"{instant}매일 새벽 2시에 한 번 더 확인하고 현황 메일을 보냅니다."
    if reminder:
        text += f' <span class="cfg">{reminder}</span>'
    return f'<p class="schedule">{CLOCK_ICON}<span>{text}</span></p>'


def page(title: str, body: str) -> str:
    user = getattr(_request, "user", None)
    who = (f'<span class="who"><span class="who-name">{esc(user.get("name") or user["username"])} · </span><a href="/logout">로그아웃</a></span>'
           if user else "")
    path = getattr(_request, "path", "") or ""
    links = [("/submit", "자료 제출"), ("/", "제출 현황"), ("/runs", "실행 기록")]
    if is_admin(user):
        links.append(("/export", "일괄등록 파일"))
    dashboard = getattr(_request, "dashboard", "") if is_admin(user) else ""

    def current(href: str) -> bool:
        return path == "/" if href == "/" else (path == href or path.startswith(href + "/"))

    nav = "".join(f'<a href="{href}"{" class=on" if current(href) else ""}>{label}</a>' for href, label in links)
    if dashboard:   # 관리자만: Superset 대시보드로 건너가기(대시보드 위 안내에 이 화면으로 돌아오는 링크가 있다)
        nav += f'<a class="ext" href="{esc(dashboard)}">대시보드{EXT_ICON}</a>'
    return f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} · 통계수집·검수</title>
{FONT_LINK}<style>{CSS}</style></head><body><header><a class="brand" href="/">통계수집·검수</a>
<nav>{nav}</nav>{who}</header><main>{body}</main></body></html>"""


class App:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.database_url)
        self.db.init_schema()
        self.db.sync_registry(Registry.load(settings.registry).entries)   # 연결표를 손으로 고친 뒤 다시 켜면 Superset에도 반영
        self.accounts = submit_mod.Accounts(self.db)

    def dashboard_url(self, host: str) -> str:
        web = self.settings.web
        name = host.rsplit(":", 1)[0].strip("[]").lower()
        if name in {"127.0.0.1", "localhost", "::1"} and web.dashboard_local_url:
            return web.dashboard_local_url
        return web.dashboard_url or web.dashboard_local_url

    @property
    def auth_enabled(self) -> bool:
        return self.accounts.count() > 0

    def login_page(self, error: str = "", next_url: str = "/") -> str:
        return page("로그인", f"""<div class="login"><h1>로그인</h1><div class="sub">통계수집·검수 자료 제출</div>
<form method="post" action="/login"><input type="hidden" name="next" value="{esc(next_url)}">
<label>아이디<input type="text" name="username" autocomplete="username" required autofocus></label>
<label>비밀번호<input type="password" name="password" autocomplete="current-password" required></label>
{f'<p class="err">{esc(error)}</p>' if error else ''}<button type="submit">로그인</button></form>
<p class="muted">계정이 없으면 통계 담당 관리자에게 요청하세요.</p></div>""")

    def submit_page(self, user: dict | None, message: str = "") -> str:
        season = season_line(self.settings.season, date.today())
        rows = self.stat_rows()
        email = (user or {}).get("email") or ""
        is_admin = bool((user or {}).get("is_admin")) or user is None
        mine = [r for r in rows if email and r["owner_email"] == email]
        stat_rows = [[badge(r["state"]), f'<a href="/stat/{urllib.parse.quote(r["yearbook_code"])}">{esc(r["yearbook_code"])}</a>',
                      esc(r["title"]), esc(r["sheet_name"]), esc(r["latest_period"])] for r in mine]
        history = submit_mod.submissions(self.db, None if is_admin else user["username"])
        hist_rows = []
        for h in history:
            result = json.loads(h["result_json"] or "{}")
            verdict = ("오류 의심" if h["errors"] else "확인 필요" if h["warnings"] else "정상")
            hist_rows.append([f'<a href="/submit/{h["id"]}">{esc(h["submitted_at"])}</a>', esc(h["username"]),
                              esc(h["original_name"]), esc(result.get("status", "")), badge(verdict),
                              esc(h["errors"]), esc(h["warnings"])])
        mine_html = (table_html(["상태", "연보 표", "통계명", "제출 시트 이름", "적재된 최신 연도"], stat_rows) if mine else
                     '<div class="empty">' + ("연결표에 내 메일 주소로 등록된 통계가 없습니다. 관리자에게 담당 통계 등록을 요청하세요."
                                             if email else "로그인하면 내가 맡은 통계 목록이 여기에 보입니다.") + "</div>")
        return page("자료 제출", f"""<h1>자료 제출</h1>
<div class="sub">기준 최신 연도 {self.settings.validation.resolved_target_year()}년{(' · ' + esc(season)) if season else ''}</div>
{f'<div class="box"><span class="err">{esc(message)}</span></div>' if message else ''}
{schedule_notice(self.settings, is_admin)}
<div class="box"><form method="post" action="/submit" enctype="multipart/form-data"><div class="form-row">
<input type="file" name="file" accept=".hwpx,.xlsx,.xlsm" required><button type="submit">제출하고 미리 검증</button></div></form>
<p class="muted"><b>한글 원고(.hwpx)</b>: 담당 통계 페이지(또는 장 전체)의 연보 원고를 올리세요. 표 번호·기준일·단위·표 값을 읽어 바로 보여 드립니다.
한글(.hwp)은 '다른 이름으로 저장 → HWPX'로 바꿔 올려 주세요.<br>
<b>엑셀(.xlsx)</b>: 통합개방관리시스템 일괄등록 양식(첫 열 '기준년도')도 그대로 받습니다. <b>시트 이름은 바꾸지 마세요</b>.
오류가 있으면 고쳐서 다시 올리면 됩니다.</p></div>
<h2>내 담당 통계</h2>{mine_html}
<h2>{'전체' if is_admin else '내'} 제출 이력</h2>
{table_html(["제출 시각", "제출자", "파일", "처리", "미리 검증", "오류 의심", "확인 필요"], hist_rows, {5, 6})}""")

    def submission_detail(self, user: dict | None, sid: int) -> str | None:
        rows = self.db.query("SELECT * FROM web_submissions WHERE id = ?", (sid,))
        if not rows:
            return None
        sub = rows[0]
        if user and not user.get("is_admin") and sub["username"] != user["username"]:
            return None
        result = json.loads(sub["result_json"] or "{}")
        if result.get("kind") == "hwpx":
            return self.hwpx_detail(sub, result)
        status = result.get("status", "")
        if status == "이미 처리됨":
            note = f'<span class="muted">같은 내용의 파일이 이미 처리되었습니다({esc(result.get("processed_status"))}). 다시 적재하지 않습니다.</span>'
        elif status == "이미 제출 폴더에 있음":
            note = '<span class="muted">같은 내용의 파일이 이미 제출되어 다음 실행을 기다리고 있습니다.</span>'
        elif sub["errors"]:
            note = '<span class="err">오류 의심 항목이 있어 이 상태로는 적재되지 않습니다(보류). 고쳐서 다시 올려 주세요.</span>'
        else:
            note = '<span class="ok">제출되었습니다. 다음 정기 실행 때 적재됩니다.</span>'
        load_on_warning = self.settings.validation.load_on_warning
        def plan(t):
            if t["status"] == "건너뜀" or not t["yearbook_code"]:
                return "적재 안 함"
            if t["status"] == "오류 의심" or (t["status"] == "확인 필요" and not load_on_warning):
                return "보류"
            return "적재"
        table_rows = [[esc(t["sheet_name"]), esc(t["yearbook_code"] or "미등록"), badge(t["status"] or "건너뜀"),
                       badge(plan(t)), esc(t["rows"]), esc(t["note"] if t["status"] == "건너뜀" else "")]
                      for t in result.get("tables", [])]
        issue_rows = [[badge(i["severity"]), esc(i["sheet_name"]), esc(i.get("row_no") or ""), esc(i.get("column_name") or ""),
                       esc(i["rule_id"]), esc(i["message"])] for i in result.get("issues", [])]
        return page("제출 결과", f"""<h1>제출 결과</h1>
<div class="sub">{esc(sub["submitted_at"])} · {esc(sub["username"])} · {esc(sub["original_name"])} · <a href="/submit">← 자료 제출로</a></div>
<div class="box">{note}</div>{self.trigger_box(int(sub["id"])) if status == "제출됨" else ""}
<h2>시트별 결과</h2>{table_html(["시트", "연보 표", "미리 검증", "예정 처리", "연도 수", "비고"], table_rows, {4})}
<h2>검증 항목 ({len(issue_rows)}건)</h2>{table_html(["등급", "시트", "행", "항목", "규칙", "내용"], issue_rows)}""")

    def after_submit(self, sid: int, username: str) -> None:
        """새로 들어온 제출이면 바로 정기 실행을 요청한다(새벽 2시를 기다리지 않음)."""
        rows = self.db.query("SELECT result_json FROM web_submissions WHERE id = ?", (sid,))
        status = json.loads(rows[0]["result_json"] or "{}").get("status") if rows else ""
        if status == "제출됨":
            trigger_mod.request(self.settings, self.db, submission_id=sid, by=username)

    def trigger_box(self, sid: int) -> str:
        log = trigger_mod.latest_for(self.db, sid)
        if not log:
            if self.settings.trigger.mode == "off":
                return '<div class="box notice">자동 처리가 꺼져 있어 새벽 2시 정기 실행 때 검증·적재됩니다.</div>'
            return ""
        how = "Airflow" if log["mode"] == "airflow" else "웹페이지에서 직접"
        if log["status"] == "실패":
            text = f'<span class="err">바로 처리하지 못했습니다({esc(log["detail"])[:200]}). 새벽 2시 정기 실행 때 다시 처리됩니다.</span>'
        elif log["status"] == "완료":
            text = f'<span class="ok">처리가 끝났습니다 — {esc(log["detail"])}. <a href="/">제출 현황</a>에서 확인하세요.</span>'
        else:
            text = (f'<span class="ok">제출 즉시 검증·적재를 시작했습니다({how}, {esc(log["requested_at"])}). '
                    f'보통 1~2분 뒤 <a href="/">제출 현황</a>에 반영되고, 결과 메일이 나갑니다.</span>')
        return f'<div class="box">{text}</div>'

    def hwpx_detail(self, sub: dict, result: dict) -> str:
        stat_rows = []
        for st in result.get("statistics", []):
            tables = st.get("tables", [])
            shape = ", ".join(f"{t['rows']}행×{t['columns']}열" for t in tables) or "표 없음"
            contact = " ".join(x for x in [st.get("department"), st.get("position"), st.get("officer")] if x)
            stat_rows.append([esc(st["code"]), esc(st["title"]), esc(st.get("base_date") or "-"), esc(st.get("unit") or "-"),
                              esc(shape), esc(contact), esc(st.get("phone") or ""), esc(st.get("source") or ""),
                              esc(len(st.get("memos", [])))])
        issue_rows = [[badge(i["severity"]), esc(i["yearbook_code"]), esc(i["message"])] for i in result.get("issues", [])]
        status = result.get("status", "")
        if status == "이미 처리됨":
            note = '<span class="muted">같은 원고가 이미 처리되었습니다. 다시 적재하지 않습니다.</span>'
        elif status == "이미 제출 폴더에 있음":
            note = '<span class="muted">같은 원고가 이미 제출되어 처리를 기다리고 있습니다.</span>'
        else:
            note = '<span class="ok">원고를 받았습니다. 아래처럼 읽혔는지 확인해 주세요.</span>'
        note += self.trigger_box(int(sub["id"])).replace('<div class="box">', ' ').replace("</div>", "")
        return page("원고 제출 결과", f"""<h1>한글 원고 제출 결과</h1>
<div class="sub">{esc(sub["submitted_at"])} · {esc(sub["username"])} · {esc(sub["original_name"])} · <a href="/submit">← 자료 제출로</a></div>
<div class="box">{note}</div>
<h2>원고에서 읽은 통계 ({len(stat_rows)}개)</h2>
{table_html(["표 번호", "통계명", "기준일", "단위", "표", "담당", "전화", "출처", "메모"], stat_rows, {8})}
<h2>확인할 점 ({len(issue_rows)}건)</h2>{table_html(["등급", "표 번호", "내용"], issue_rows)}""")

    @property
    def registry(self) -> Registry:
        return Registry.load(self.settings.registry)   # 연결표를 고치면 바로 반영

    @property
    def target_year(self) -> int:
        return self.settings.validation.resolved_target_year()

    def stat_rows(self) -> list[dict[str, Any]]:
        return status_mod.compute(self.db, self.registry, self.target_year)

    # ---- 화면 -------------------------------------------------------------
    def home(self, query: dict[str, list[str]], user: dict | None = None) -> str:
        rows = self.stat_rows()
        admin = is_admin(user)
        flash = query.get("msg", [""])[0]
        targets = notify_mod.reminder_targets(rows)
        last = self.db.query("SELECT sent_at, sent_by, messages FROM mail_log WHERE kind = '수동 독촉' ORDER BY sent_at DESC LIMIT 1")
        last_line = (f"마지막 수동 독촉: {esc(last[0]['sent_at'])} · {esc(last[0]['sent_by'])} · {esc(last[0]['messages'])}통"
                     if last else "아직 수동으로 보낸 독촉 메일이 없습니다.")
        no_owner = sum(1 for r in rows if r["state"] in {status_mod.STATE_MISSING, status_mod.STATE_HELD} and not r["owner_email"])
        n_targets = sum(len(v) for v in targets.values())
        admin_actions = (f'''<div><div class="actions">
<a class="btn" href="/remind">독촉 메일 보내기 ({len(targets)}명 · {n_targets}건)</a>
<a class="btn light" href="/export">일괄등록 파일</a></div>
<div class="muted" style="margin-top:8px;text-align:right">{last_line}{f" · 담당자 메일이 없는 미제출·보류 {no_owner}건은 보낼 수 없습니다" if no_owner else ""}</div></div>'''
                         if admin else "")
        counts = status_mod.counts(rows)
        selected = query.get("state", [""])[0]
        shown = [r for r in rows if not selected or r["state"] == selected]
        progress = self.progress_panel(rows, counts, selected)
        people = {p["메일"]: p for p in owners_mod.load(owners_mod.path_for(self.settings.registry)) if p["메일"]}

        def owner_cell(mail_addr: str) -> str:
            person = people.get(mail_addr)
            if not person:
                return esc(mail_addr)
            dept = f' <span class="muted">{esc(person["부서"])}</span>' if person["부서"] else ""
            return f'<span title="{esc(mail_addr)}">{esc(person["이름"])}{dept}</span>'

        body_rows = [
            [
                badge(r["state"]),
                f'<a href="/stat/{urllib.parse.quote(r["yearbook_code"])}">{esc(r["yearbook_code"])}</a>',
                esc(r["title"]),
                owner_cell(r["owner_email"]),
                esc(r["latest_period"]),
                esc(r["last_file"]),
                badge(r["last_result"]) if r["last_result"] else "",
                f'<a href="/runs/{urllib.parse.quote(r["last_run_id"])}">{esc(r["last_processed_at"])}</a>' if r["last_run_id"] else "",
            ]
            for r in shown
        ]
        note = "" if rows else '<div class="empty">연결표(config/registry.csv)에 등록된 통계가 없습니다.</div>'
        return page(
            "제출 현황",
            f"<div class='page-head'><div><h1>제출 현황</h1><div class='sub'>기준 최신 연도 {self.target_year}년"
            + " · <a href='/status.csv'>CSV 내려받기</a></div></div>" + admin_actions + "</div>"
            + (f'<div class="box"><span class="ok">{esc(flash)}</span></div>' if flash else "")
            + progress
            + schedule_notice(self.settings, admin)
            + table_html(["상태", "연보 표 번호", "통계명", "담당자", "적재된 최신 연도", "마지막 제출 파일", "마지막 검증", "마지막 처리"], body_rows)
            + note,
        )

    def progress_panel(self, rows: list[dict[str, Any]], counts: dict[str, int], selected: str) -> str:
        """전체 통계를 네 상태로 나눈 막대 하나 + 마감 D-day. 막대 칸과 범례를 누르면 그 상태로 표를 거른다."""
        total = len(rows)
        done = counts[status_mod.STATE_DONE] + counts[status_mod.STATE_DONE_CHECK]
        season = self.settings.season
        left = season.days_left(date.today()) if season.deadline else None
        if left is None:
            dday = '<span class="dday none">마감일 미정</span>'
        elif left > 0:
            dday = f'<span class="dday">마감 {esc(season.deadline)} · D-{left}</span>'
        elif left == 0:
            dday = f'<span class="dday late">오늘 마감 ({esc(season.deadline)})</span>'
        else:
            dday = f'<span class="dday late">마감 {-left}일 지남 ({esc(season.deadline)})</span>'
        segments = "".join(
            f'<a class="{STATE_CLASS[s]}" style="flex:{counts[s]}" href="/?state={urllib.parse.quote(s)}" '
            f'title="{esc(s)} {counts[s]}건" aria-label="{esc(s)} {counts[s]}건"></a>'
            for s in status_mod.STATES if counts[s]
        )
        legend = f'<a href="/"{" class=on" if not selected else ""}>전체 <b>{total}</b></a>' + "".join(
            f'<a href="/?state={urllib.parse.quote(s)}" class="{"on " if s == selected else ""}{"" if counts[s] else "zero"}">'
            f'<span class="badge {STATE_CLASS[s]}"></span>{esc(s)} <b>{counts[s]}</b></a>'
            for s in status_mod.STATES
        )
        return (f'<section class="progress"><div class="head"><span class="big">{done}</span>'
                f'<span class="of">/ {total}건 제출 완료</span>{dday}</div>'
                f'<div class="bar">{segments}</div><div class="legend">{legend}</div></section>')

    # ---- 독촉 메일 (관리자) ------------------------------------------------
    def remind_page(self, message: str = "") -> str:
        rows = self.stat_rows()
        targets = notify_mod.reminder_targets(rows)
        mail = self.settings.mail
        problems = []
        if not mail.enabled or not mail.smtp_host:
            problems.append("메일 발송이 꺼져 있습니다(settings.toml [mail] enabled).")
        elif mail.username and not mail.password:
            problems.append("이 웹페이지가 메일 비밀번호를 모릅니다. deploy/run_web.sh 로 웹페이지를 다시 켜 주세요(키체인에서 읽음).")
        table_rows = [[esc(owner), esc(len(items)),
                       "<br>".join(f"{badge(r['state'])} {esc(r['yearbook_code'])} {esc(r['title'])}" for r in items)]
                      for owner, items in sorted(targets.items())]
        preview = notify_mod.owner_reminders(rows, mail=mail, season=self.settings.season,
                                               instant=self.settings.trigger.mode != "off")
        sample = preview[0] if preview else None
        sample_html = (f"<h2>메일 미리보기 (첫 번째 담당자)</h2><pre><b>제목: {esc(sample['Subject'])}</b>\n\n{esc(sample.get_content())}</pre>"
                       if sample else "")
        can_send = bool(targets) and not problems
        form = (f'''<form method="post" action="/remind" onsubmit="this.querySelector('button').disabled=true">
<input type="hidden" name="expected" value="{len(targets)}">
<button class="warn" type="submit">{len(targets)}명에게 지금 보내기</button>
<span class="muted"> 관리자({esc(", ".join(mail.admin) or "-")})에게도 발송 결과가 갑니다.</span></form>''' if can_send else "")
        return page("독촉 메일", f'''<h1>독촉 메일 보내기</h1>
<div class="sub">미제출·보류(수정 필요) 통계가 있는 담당자에게 지금 바로 메일을 보냅니다. 새벽 2시 정기 실행과 별개입니다. · <a href="/">← 제출 현황</a></div>
{f'<div class="box"><span class="err">{esc(message)}</span></div>' if message else ''}
{"".join(f'<div class="box"><span class="err">{esc(p)}</span></div>' for p in problems)}
<div class="box">{form or '<span class="muted">보낼 대상이 없거나 메일 설정을 먼저 고쳐야 합니다.</span>'}</div>
<h2>받는 사람 ({len(targets)}명)</h2>{table_html(["담당자", "건수", "통계"], table_rows, {1})}
{sample_html}''')

    def send_reminders(self, user: dict | None, expected: str) -> tuple[bool, str]:
        rows = self.stat_rows()
        targets = notify_mod.reminder_targets(rows)
        if str(len(targets)) != expected:
            return False, "그 사이 대상이 바뀌었습니다. 목록을 다시 확인하고 보내 주세요."
        mail = self.settings.mail
        messages = notify_mod.owner_reminders(rows, mail=mail, season=self.settings.season,
                                               instant=self.settings.trigger.mode != "off")
        if not messages:
            return False, "보낼 대상이 없습니다."
        sender_name = (user or {}).get("username", "local")
        lines = [f"{sender_name} 님이 현황 화면에서 독촉 메일 {len(messages)}통을 보냈습니다.", ""]
        lines += [f"- {owner}: " + ", ".join(r["yearbook_code"] for r in items) for owner, items in sorted(targets.items())]
        all_messages = list(messages)
        if mail.admin:
            all_messages.append(notify_mod.compose(f"[통계수집·검수] 독촉 메일 발송 결과 ({len(messages)}통)", "\n".join(lines) + "\n",
                                                   sender=mail.sender, recipients=mail.admin, attachments=[]))
        try:
            delivery = notify_mod.deliver(all_messages, mail, self.settings.runs / "manual_outbox")
        except Exception as error:
            return False, f"발송 실패: {type(error).__name__}: {error}"
        held = delivery.get("held_fake_address", 0)
        self.db.record_mail(kind="수동 독촉", sent_by=sender_name, recipients=sorted(targets), messages=len(messages),
                            detail="; ".join(lines[2:]) + (f" (가상 주소 {held}통 보관)" if held else ""))
        if not mail.enabled:
            return True, f"메일 발송이 꺼져 있어 독촉 메일 {len(messages)}통을 보관만 했습니다."
        message = f"독촉 메일 {len(messages)}통을 처리했습니다"
        if held:
            message += f" — 그중 {held}통은 가상 주소(@{', @'.join(mail.hold_domains)})라 보내지 않고 보관했습니다"
        return True, message + "."

    # ---- 일괄등록 파일 (관리자) ----------------------------------------------
    def export_page(self) -> str:
        rows = self.stat_rows()
        states = {r["yearbook_code"]: r for r in rows}
        codes = bulk_mod.exportable_codes(self.db)
        table_rows = []
        for code in codes:
            data = bulk_mod.table_data(self.db, code)
            entry = self.registry.by_code(code)
            periods = data["periods"] if data else []
            state = states.get(code, {}).get("state", "")
            table_rows.append([
                esc(code), esc(entry.title if entry else ""), esc(entry.sheet_name if entry else (data or {}).get("sheet_name", "")),
                esc(f"{periods[0]}~{periods[-1]}" if periods else ""), esc((data or {}).get("cells", "")),
                esc((data or {}).get("loaded_at", "")), badge(state) if state else "",
                f'<a href="/export/file/{urllib.parse.quote(code)}">엑셀</a>',
            ])
        return page("일괄등록 파일", f'''<h1>통합개방관리시스템 일괄등록 파일</h1>
<div class="sub">적재된 값으로 통계마다 일괄등록 엑셀(시트 하나, 첫 열 '기준년도')을 만듭니다. 사이트에서 통계를 하나씩 눌러 들어가 올리세요.</div>
<div class="box"><div class="actions"><a class="btn" href="/export/all.zip">전체 내려받기 (zip, 업로드 순서표 포함 · {len(codes)}건)</a>
<span class="muted">정기 실행 때 새로 적재된 통계만 묶은 파일은 실행 기록 화면에서 받을 수 있습니다.</span></div></div>
{self.hwpx_export_section()}
<h2>엑셀 제출로 적재된 통계</h2>
{table_html(["연보 표", "통계명", "시트 이름", "기준년도", "값 칸 수", "최근 적재", "제출 현황", "내려받기"], table_rows, {4})}''')

    def hwpx_export_section(self, message: str = "") -> str:
        latest = submit_mod.latest_hwp_statistics(self.db)
        rows = [[esc(r["yearbook_code"]), esc(r["title"]), esc(r["target_year"] or "-"), esc(r["submitted_by"]),
                 esc(r["submitted_at"]),
                 f'<a href="/submit/{esc(r["submission_id"])}">제출 #{esc(r["submission_id"])}</a>'] for r in latest]
        return f'''<h2>한글 원고 → 통합개방관리시스템 업로드 파일</h2>
<div class="box">{f'<p class="err">{esc(message)}</p>' if message else ''}
<form method="post" action="/export/hwpx" enctype="multipart/form-data">
<p><b>① 시스템에서 내려받은 파일</b> (.xls/.xlsx 여러 개 또는 .zip) — 올릴 통계의 현재 파일을 통합개방관리시스템에서 내려받아 그대로 올리세요.<br>
<input type="file" name="system" accept=".xls,.xlsx,.zip" multiple required></p>
<p><b>② 한글 원고</b> (.hwpx, 선택) — 비워 두면 아래 '제출된 원고'의 통계별 최신 내용을 씁니다.<br>
<input type="file" name="hwpx" accept=".hwpx" multiple></p>
<p>기준 연도 <input type="text" name="year" placeholder="비우면 원고의 기준일 연도" style="width:200px">
<button type="submit">업로드 파일 만들기</button></p></form>
<p class="muted">통계 이름으로 시스템 파일과 원고를 짝짓고, 과거 연도는 시스템 파일 그대로 둔 채 올해 행을 덧붙입니다.
결과 zip에는 통계별 .xlsx와 <b>00_업로드_순서표.xlsx</b>(검토 사항·원고 메모 포함)가 들어 있습니다.</p></div>
<h2>제출된 원고 (통계별 최신 {len(rows)}건)</h2>
{table_html(["표 번호", "통계명", "기준 연도", "제출자", "제출 시각", "원고"], rows)}'''

    def build_hwpx_package(self, parts: list[tuple[str, str | None, bytes]]) -> str:
        system_uploads = [(f, d) for n, f, d in parts if n == "system" and f and d]
        hwpx_uploads = [(f, d) for n, f, d in parts if n == "hwpx" and f and d]
        year_text = next((d.decode("utf-8", "replace").strip() for n, f, d in parts if n == "year"), "")
        if not system_uploads:
            raise ValueError("시스템에서 내려받은 파일을 올려 주세요.")
        if year_text and not re.fullmatch(r"\d{4}", year_text):
            raise ValueError("기준 연도는 2025처럼 네 자리 숫자로 적어 주세요.")
        stats: list[hwpx_mod.HwpStatistic] = []
        for name, data in hwpx_uploads:
            stats += hwpx_mod.parse(data)
        if not hwpx_uploads:
            stats = [hwpx_mod.HwpStatistic.from_dict(json.loads(r["data_json"])) for r in submit_mod.latest_hwp_statistics(self.db)]
        if not stats:
            raise ValueError("원고가 없습니다. 한글 원고를 함께 올리거나, 담당자가 먼저 원고를 제출해야 합니다.")
        files, problems = upload_mod.read_system_files(system_uploads)
        data, results = upload_mod.build_package(stats, files, target_year=int(year_text) if year_text else None,
                                                 problems=problems)
        folder = self.settings.runs / "_exports"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"업로드파일_{date.today():%Y%m%d}_{len(list(folder.glob('*.zip'))) + 1:03d}.zip"
        (folder / name).write_bytes(data)
        made = [r for r in results if r.output]
        rows = [[badge("정상" if r.output and not r.warnings else "확인 필요" if r.output else "건너뜀"),
                 esc(r.code), esc(r.title), esc(r.file_name), esc(r.kind), esc(r.target_year or ""), esc(r.added),
                 esc(r.status), "<br>".join(esc(w) for w in r.warnings), "<br>".join(esc(m) for m in r.memos)]
                for r in results]
        problem_html = "".join(f'<div class="box"><span class="err">{esc(p)}</span></div>' for p in problems)
        return page("업로드 파일", f'''<h1>통합개방관리시스템 업로드 파일</h1>
<div class="sub">만든 파일 {len(made)}개 · 원고 통계 {len(stats)}개 · 시스템 파일 {len(files)}개 · <a href="/export">← 일괄등록 파일</a></div>
<div class="box"><div class="actions"><a class="btn" href="/export/download/{urllib.parse.quote(name)}">zip 내려받기 ({esc(name)})</a>
<span class="muted">'확인 필요' 줄의 검토 사항을 보고 올리세요. 같은 내용이 순서표에도 들어 있습니다.</span></div></div>
{problem_html}
{table_html(["판정", "표 번호", "통계명", "올릴 파일", "모양", "기준년도", "추가 행", "상태", "검토 사항", "원고 메모"], rows, {6})}''')

    def export_download(self, name: str) -> Path | None:
        if "/" in name or "\\" in name or name.startswith(".") or not name.endswith(".zip"):
            return None
        path = self.settings.runs / "_exports" / name
        return path if path.is_file() else None

    def export_all(self) -> bytes:
        data, _ = bulk_mod.build(self.db, self.registry, stat_rows=self.stat_rows())
        return data

    def export_one(self, code: str) -> tuple[str, bytes] | None:
        data = bulk_mod.table_data(self.db, code)
        if data is None:
            return None
        entry = self.registry.by_code(code)
        sheet = (entry.sheet_name if entry else "") or data["sheet_name"] or code
        return bulk_mod.file_name_for(code, entry.title if entry else ""), bulk_mod.table_workbook(code, data, sheet)

    def runs(self) -> str:
        recorded = {r["run_id"]: r for r in self.db.query("SELECT run_id, finished_at, summary_json FROM pipeline_runs")}
        run_ids = set(recorded)
        if self.settings.runs.exists():
            run_ids |= {p.name for p in self.settings.runs.iterdir() if p.is_dir()}
        rows = []
        for run_id in sorted(run_ids, reverse=True)[:200]:
            info = recorded.get(run_id)
            summary = json.loads(info["summary_json"]) if info else {}
            ext = summary.get("external") or {}
            rows.append(
                [
                    f'<a href="/runs/{urllib.parse.quote(run_id)}">{esc(run_id)}</a>',
                    esc(info["finished_at"]) if info else '<span class="muted">진행 중 또는 중단</span>',
                    esc(summary.get("files", "")),
                    esc(summary.get("tables", "")),
                    esc(summary.get("loaded_tables", "")),
                    esc(summary.get("issues", "")),
                    esc("연동 실패" if ext.get("error") else (f"이슈 {ext.get('issues')}" if "issues" in ext else "")),
                ]
            )
        return page("실행 기록", "<h1>실행 기록</h1><div class='sub'>최근 200회</div>"
                    + table_html(["실행 ID", "완료 시각", "파일", "표", "적재한 표", "검증 항목", "검수 프로그램"], rows, {2, 3, 4, 5}))

    def run_detail(self, run_id: str) -> str | None:
        run_dir = self.settings.run_dir(run_id)
        results = self.db.query("SELECT * FROM table_results WHERE run_id = ? ORDER BY file_name, sheet_name", (run_id,))
        issues = self.db.query(
            "SELECT * FROM validation_issues WHERE run_id = ? ORDER BY CASE severity WHEN '오류 의심' THEN 0 WHEN '확인 필요' THEN 1 ELSE 2 END, file_name, sheet_name, row_no",
            (run_id,),
        )
        if not results and not issues and not run_dir.exists():
            return None
        if not issues and (run_dir / "validated.json").exists():   # 적재 전 단계에서 멈춘 실행
            issues = json.loads((run_dir / "validated.json").read_text(encoding="utf-8"))["issues"]
        summary = (run_dir / "요약.txt").read_text(encoding="utf-8") if (run_dir / "요약.txt").exists() else ""
        downloads = []
        if run_dir.exists():
            for path in sorted(run_dir.iterdir()):
                if path.is_file() and path.suffix.lower() in DOWNLOAD_SUFFIXES and path.name not in {"collected.json", "tables.json", "validated.json"}:
                    downloads.append(f'<a href="/runs/{urllib.parse.quote(run_id)}/files/{urllib.parse.quote(path.name)}">{esc(path.name)}</a>')
        result_rows = [
            [esc(r["file_name"]), esc(r["sheet_name"]),
             f'<a href="/stat/{urllib.parse.quote(r["yearbook_code"])}">{esc(r["yearbook_code"])}</a>' if r["yearbook_code"] else "",
             badge(r["status"]), badge(r["action"]), esc(r["errors"]), esc(r["warnings"])]
            for r in results
        ]
        issue_rows = [
            [badge(i["severity"]), esc(i["yearbook_code"]), esc(i["sheet_name"]), esc(i.get("row_no") or ""),
             esc(i.get("column_name") or ""), esc(i["rule_id"]), esc(i["message"])]
            for i in issues
        ]
        return page(
            f"실행 {run_id}",
            f"<h1>실행 {esc(run_id)}</h1>"
            + (f'<div class="sub dl">내려받기: {"".join(downloads)}</div>' if downloads else "")
            + "<h2>표별 처리 결과</h2>"
            + table_html(["파일", "시트", "연보 표", "검증 결과", "처리", "오류 의심", "확인 필요"], result_rows, {5, 6})
            + f"<h2>검증 항목 ({len(issues)}건)</h2>"
            + table_html(["등급", "연보 표", "시트", "행", "항목", "규칙", "내용"], issue_rows)
            + ("<h2>요약 (메일 본문)</h2><pre>" + esc(summary) + "</pre>" if summary else ""),
        )

    def stat_detail(self, code: str) -> str | None:
        entry = self.registry.by_code(code)
        values = self.db.query("SELECT period, item, value_text FROM observations WHERE yearbook_code = ?", (code,))
        if entry is None and not values:
            return None
        columns = self.db.structure(code) or sorted({v["item"] for v in values})
        grid: dict[str, dict[str, str]] = {}
        for v in values:
            grid.setdefault(v["period"], {})[v["item"]] = v["value_text"]
        value_rows = [[esc(p)] + [esc(grid[p].get(c, "")) for c in columns] for p in sorted(grid, reverse=True)]
        revisions = self.db.query(
            "SELECT period, item, old_value_text, new_value_text, run_id, changed_at FROM observation_revisions WHERE yearbook_code = ? ORDER BY changed_at DESC",
            (code,),
        )
        history = self.db.query("SELECT * FROM table_results WHERE yearbook_code = ? ORDER BY processed_at DESC, run_id DESC", (code,))
        recent_issues = self.db.query(
            "SELECT * FROM validation_issues WHERE yearbook_code = ? AND run_id = ? ORDER BY row_no",
            (code, history[0]["run_id"]),
        ) if history else []
        state = next((r["state"] for r in self.stat_rows() if r["yearbook_code"] == code), "")
        title = entry.title if entry and entry.title else code
        return page(
            f"{code} {title}",
            f"<h1>{esc(code)} {esc(title)} {badge(state) if state else ''}</h1>"
            + "<div class='sub'>"
            + (f"제출 시트 이름: {esc(entry.sheet_name)} · 담당자: {esc(entry.owner_email or '-')} · 단위: {esc(entry.unit or '-')}" if entry else "연결표에 없는 표")
            + "</div>"
            + "<h2>적재된 값 (최근 연도부터)</h2>"
            + table_html(["기준년도", *columns], value_rows, set(range(1, len(columns) + 1)))
            + "<h2>최근 제출의 검증 항목</h2>"
            + table_html(["등급", "행", "항목", "규칙", "내용"],
                         [[badge(i["severity"]), esc(i["row_no"] or ""), esc(i["column_name"]), esc(i["rule_id"]), esc(i["message"])] for i in recent_issues])
            + "<h2>값 수정 이력</h2>"
            + table_html(["기준년도", "항목", "이전 값", "새 값", "실행", "시각"],
                         [[esc(r["period"]), esc(r["item"]), esc(r["old_value_text"]), esc(r["new_value_text"]),
                           f'<a href="/runs/{urllib.parse.quote(r["run_id"])}">{esc(r["run_id"])}</a>', esc(r["changed_at"])] for r in revisions])
            + "<h2>제출·처리 이력</h2>"
            + table_html(["처리 시각", "실행", "파일", "검증 결과", "처리", "오류 의심", "확인 필요"],
                         [[esc(h["processed_at"]), f'<a href="/runs/{urllib.parse.quote(h["run_id"])}">{esc(h["run_id"])}</a>',
                           esc(h["file_name"]), badge(h["status"]), badge(h["action"]), esc(h["errors"]), esc(h["warnings"])] for h in history],
                         {5, 6}),
        )

    def status_csv(self) -> bytes:
        buffer_path = io.StringIO()
        import csv

        writer = csv.writer(buffer_path)
        writer.writerow([label for _, label in status_mod.CSV_COLUMNS])
        for row in self.stat_rows():
            writer.writerow([row.get(key, "") for key, _ in status_mod.CSV_COLUMNS])
        return ("﻿" + buffer_path.getvalue()).encode("utf-8")

    def run_file(self, run_id: str, name: str) -> Path | None:
        if not RUN_ID_RE.match(run_id) or "/" in name or "\\" in name or name.startswith("."):
            return None
        path = self.settings.run_dir(run_id) / name
        if path.suffix.lower() not in DOWNLOAD_SUFFIXES or not path.is_file():
            return None
        return path


COOKIE = "statpipe_session"
PUBLIC_PATHS = {"login", "health", "robots.txt"}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "statpipe-web"

        def log_message(self, fmt: str, *args) -> None:  # 접속 기록을 짧게
            print(f"[web] {self.address_string()} {fmt % args}")

        def send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def html(self, text: str | None, status: int = 200, extra: dict[str, str] | None = None) -> None:
            if text is None:
                return self.send(404, page("없음", "<h1>찾을 수 없습니다</h1>").encode("utf-8"), "text/html; charset=utf-8")
            self.send(status, text.encode("utf-8"), "text/html; charset=utf-8", extra)

        def redirect(self, location: str, extra: dict[str, str] | None = None) -> None:
            self.send(303, b"", "text/plain", {"Location": location, **(extra or {})})

        def token(self) -> str | None:
            cookie = self.headers.get("Cookie", "")
            for part in cookie.split(";"):
                key, _, value = part.strip().partition("=")
                if key == COOKIE:
                    return value
            return None

        def current_user(self) -> dict | None:
            return app.accounts.user_for(self.token())

        def guard(self, parts: list[str]) -> tuple[bool, dict | None]:
            """로그인이 필요한데 안 되어 있으면 로그인 화면으로 보내고 False."""
            user = self.current_user()
            _request.user = user
            _request.path = urllib.parse.urlparse(self.path).path
            _request.dashboard = app.dashboard_url(self.headers.get("Host", ""))
            if app.auth_enabled and not user and (not parts or parts[0] not in PUBLIC_PATHS):
                self.redirect("/login?next=" + urllib.parse.quote(self.path))
                return False, None
            return True, user

        def read_body(self, limit: int) -> bytes | None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > limit:
                return None
            return self.rfile.read(length) if length else b""

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            parts = [urllib.parse.unquote(p) for p in parsed.path.split("/") if p]
            query = urllib.parse.parse_qs(parsed.query)
            try:
                ok, user = self.guard(parts)
                if not ok:
                    return
                if parts == ["robots.txt"]:   # 외부 공개 시 검색엔진 수집 막기
                    return self.send(200, b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8")
                if parts == ["login"]:
                    return self.html(app.login_page(next_url=safe_next(query.get("next", ["/submit"])[0])))
                if parts == ["logout"]:
                    app.accounts.logout(self.token())
                    return self.redirect("/login", {"Set-Cookie": f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"})
                if parts == ["submit"]:
                    return self.html(app.submit_page(user))
                if len(parts) == 2 and parts[0] == "submit" and parts[1].isdigit():
                    return self.html(app.submission_detail(user, int(parts[1])))
                if not parts:
                    return self.html(app.home(query, user))
                if parts and parts[0] in {"remind", "export"} and not is_admin(user):
                    return self.html(page("권한 없음", "<h1>관리자만 쓸 수 있는 화면입니다</h1>"), 403)
                if parts == ["remind"]:
                    return self.html(app.remind_page())
                if parts == ["export"]:
                    return self.html(app.export_page())
                if parts == ["export", "all.zip"]:
                    filename = urllib.parse.quote(f"일괄등록_{date.today():%Y%m%d}.zip")
                    return self.send(200, app.export_all(), "application/zip",
                                     {"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
                if len(parts) == 3 and parts[:2] == ["export", "download"]:
                    path = app.export_download(parts[2])
                    if path is None:
                        return self.html(None)
                    return self.send(200, path.read_bytes(), "application/zip",
                                     {"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(path.name)}"})
                if len(parts) == 3 and parts[:2] == ["export", "file"]:
                    found = app.export_one(parts[2])
                    if found is None:
                        return self.html(None)
                    name, data = found
                    return self.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                     {"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}"})
                if parts == ["status.csv"]:
                    filename = urllib.parse.quote("제출현황.csv")
                    return self.send(200, app.status_csv(), "text/csv; charset=utf-8",
                                     {"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
                if parts == ["runs"]:
                    return self.html(app.runs())
                if len(parts) == 2 and parts[0] == "runs":
                    return self.html(app.run_detail(parts[1]) if RUN_ID_RE.match(parts[1]) else None)
                if len(parts) == 4 and parts[0] == "runs" and parts[2] == "files":
                    path = app.run_file(parts[1], parts[3])
                    if path is None:
                        return self.html(None)
                    filename = urllib.parse.quote(path.name)
                    return self.send(200, path.read_bytes(), "application/octet-stream",
                                     {"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
                if len(parts) == 2 and parts[0] == "stat":
                    return self.html(app.stat_detail(parts[1]))
                if parts == ["health"]:
                    return self.send(200, b"ok", "text/plain")
                return self.html(None)
            except Exception as error:  # 화면 오류가 서버를 멈추지 않게
                self.send(500, page("오류", f"<h1>화면을 만들지 못했습니다</h1><pre>{esc(error)}</pre>").encode("utf-8"),
                          "text/html; charset=utf-8")
            finally:
                _request.user = None

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            parts = [p for p in parsed.path.split("/") if p]
            try:
                if parts == ["login"]:
                    body = self.read_body(10_000) or b""
                    form = urllib.parse.parse_qs(body.decode("utf-8", "replace"))
                    username = form.get("username", [""])[0].strip()
                    next_url = safe_next(form.get("next", ["/submit"])[0])
                    token = app.accounts.login(username, form.get("password", [""])[0])
                    if not token:
                        message = (f"로그인 실패가 많아 {submit_mod.LOGIN_LOCK_MINUTES}분 동안 막혔습니다. 잠시 후 다시 시도하세요."
                                   if app.accounts.is_locked(username) else "아이디 또는 비밀번호가 맞지 않습니다.")
                        return self.html(app.login_page(message, next_url), 401)
                    return self.redirect(next_url, {"Set-Cookie": f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={submit_mod.SESSION_HOURS * 3600}"})
                ok, user = self.guard(parts)
                if not ok:
                    return
                if parts == ["export", "hwpx"]:
                    if not is_admin(user):
                        return self.html(page("권한 없음", "<h1>관리자만 쓸 수 있는 기능입니다</h1>"), 403)
                    body = self.read_body(200 * 1024 * 1024)
                    if body is None:
                        return self.html(page("너무 큼", "<h1>올린 파일이 너무 큽니다(최대 200MB)</h1>"), 413)
                    parts_all = submit_mod.parse_multipart_all(self.headers.get("Content-Type", ""), body)
                    try:
                        return self.html(app.build_hwpx_package(parts_all))
                    except (ValueError, hwpx_mod.HwpxError) as error:
                        return self.html(page("일괄등록 파일", "<h1>일괄등록 파일</h1>" + app.hwpx_export_section(str(error))), 400)
                if parts == ["remind"]:
                    if not is_admin(user):
                        return self.html(page("권한 없음", "<h1>관리자만 쓸 수 있는 기능입니다</h1>"), 403)
                    form = urllib.parse.parse_qs((self.read_body(10_000) or b"").decode("utf-8", "replace"))
                    ok, message = app.send_reminders(user, form.get("expected", [""])[0])
                    if not ok:
                        return self.html(app.remind_page(message), 400)
                    return self.redirect("/?msg=" + urllib.parse.quote(message))
                if parts == ["submit"]:
                    body = self.read_body(submit_mod.MAX_UPLOAD_BYTES * 3 + 1_000_000)
                    if body is None:
                        return self.html(app.submit_page(user, "파일이 너무 큽니다(최대 20MB)."), 413)
                    fields = submit_mod.parse_multipart(self.headers.get("Content-Type", ""), body)
                    filename, data = fields.get("file", (None, b""))
                    if not filename:
                        return self.html(app.submit_page(user, "올릴 파일을 고르세요."), 400)
                    username = (user or {}).get("username", "local")
                    try:
                        sid = submit_mod.save_and_preview(app.settings, app.db, username=username,
                                                          original_name=filename, data=data)
                    except submit_mod.SubmissionError as error:
                        return self.html(app.submit_page(user, str(error)), 400)
                    app.after_submit(sid, username)
                    return self.redirect(f"/submit/{sid}")
                return self.html(None)
            except Exception as error:
                self.send(500, page("오류", f"<h1>처리하지 못했습니다</h1><pre>{esc(error)}</pre>").encode("utf-8"),
                          "text/html; charset=utf-8")
            finally:
                _request.user = None

    return Handler


def safe_next(value: str) -> str:
    """로그인 후 돌아갈 주소: 이 사이트 안의 경로만 허용."""
    return value if value.startswith("/") and not value.startswith("//") and "\\" not in value else "/submit"


def serve(config_path: str | None = None, host: str = "127.0.0.1", port: int = 8050) -> None:
    app = App(load_settings(config_path))
    server = ThreadingHTTPServer((host, port), make_handler(app))
    shown = "127.0.0.1" if host in {"0.0.0.0", ""} else host
    print(f"현황·제출 화면: http://{shown}:{port}  (자료 제출: /submit, 끄려면 Ctrl+C)")
    if not app.auth_enabled:
        print("주의: 계정이 하나도 없어 로그인 없이 열려 있습니다. 'python -m statpipe add-user'로 계정을 만들면 로그인이 필요해집니다.")
    if host in {"0.0.0.0", ""}:
        print("같은 망의 다른 PC에서도 접속할 수 있습니다.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
