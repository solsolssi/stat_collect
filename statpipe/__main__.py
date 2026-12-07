"""명령줄 실행.

  python -m statpipe run                     다섯 단계를 한 번에
  python -m statpipe step validate --run-id 20261207-020000   한 단계만(앞 단계 결과 필요)
  python -m statpipe init-db                 DB 표 만들기
  python -m statpipe check-api               검수 프로그램 연결 확인
  python -m statpipe test-mail [--to 주소]    메일 설정 확인용 시험 메일 발송
  python -m statpipe export-bulk [--out 파일.zip] [표번호 ...]   통합개방관리시스템 일괄등록 파일 묶음
  python -m statpipe hwpx 원고.hwpx            한글 원고에서 읽은 통계 확인
  python -m statpipe build-upload --hwpx 원고.hwpx --system 내려받은폴더 [--year 2025] [--out 결과.zip]
                                              원고 + 시스템 파일 → 통합개방관리시스템 업로드 파일
  python -m statpipe web                     현황·제출 웹페이지 (http://127.0.0.1:8050, 제출은 /submit)
  python -m statpipe add-user 아이디 --name 이름 --email 메일 [--admin]   제출 계정 만들기
"""

from __future__ import annotations

import argparse
import json
import sys

from statpipe.config import load_settings
from statpipe.db import Database
from statpipe.registry import Registry
from statpipe.pipeline import STEPS, open_pipeline
from statpipe.yearbook_client import YearbookClient


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="statpipe", description="통계수집·검수 파이프라인")
    parser.add_argument("--config", help="설정 파일 경로 (기본: config/settings.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="수집→변환→검증→알림→적재를 한 번에 실행")
    run.add_argument("--run-id")
    step = sub.add_parser("step", help="한 단계만 실행")
    step.add_argument("name", choices=STEPS)
    step.add_argument("--run-id", required=True)
    sub.add_parser("init-db", help="DB 표 만들기")
    sub.add_parser("check-api", help="검수 프로그램 연결 확인")
    test_mail = sub.add_parser("test-mail", help="메일 설정 확인용 시험 메일 보내기")
    test_mail.add_argument("--to", action="append", help="받는 주소 (기본: 설정의 관리자)")
    hw = sub.add_parser("hwpx", help="한글 원고(.hwpx)에서 읽은 통계 보기")
    hw.add_argument("path")
    bu = sub.add_parser("build-upload", help="한글 원고 + 시스템에서 내려받은 파일 → 업로드 파일(zip)")
    bu.add_argument("--hwpx", action="append", required=True, help="한글 원고 (여러 번 줄 수 있음)")
    bu.add_argument("--system", action="append", required=True, help="시스템 파일(.xls/.xlsx/.zip) 또는 그 폴더")
    bu.add_argument("--year", type=int, help="기준 연도 (기본: 원고의 기준일 연도)")
    bu.add_argument("--out", help="결과 zip (기본: data/업로드파일_날짜.zip)")
    export = sub.add_parser("export-bulk", help="통합개방관리시스템 일괄등록 파일 + 업로드 순서표(zip)")
    export.add_argument("codes", nargs="*", help="연보 표 번호 (없으면 값이 있는 전체)")
    export.add_argument("--out", help="저장할 zip 경로 (기본: data/일괄등록_날짜.zip)")
    add_user = sub.add_parser("add-user", help="제출 웹페이지 계정 만들기 (비밀번호는 입력창에서)")
    add_user.add_argument("username")
    add_user.add_argument("--name", default="")
    add_user.add_argument("--email", default="", help="연결표의 owner_email과 같게 넣으면 '내 담당 통계'가 보임")
    add_user.add_argument("--admin", action="store_true", help="모든 제출 이력을 볼 수 있음")
    set_pw = sub.add_parser("set-password", help="제출 웹페이지 계정 비밀번호 바꾸기")
    set_pw.add_argument("username")
    sub.add_parser("list-users", help="제출 웹페이지 계정 목록")
    web = sub.add_parser("web", help="현황·제출 웹페이지 실행")
    web.add_argument("--host", default="127.0.0.1", help="0.0.0.0 이면 다른 PC에서도 접속 가능")
    web.add_argument("--port", type=int, default=8050)
    args = parser.parse_args(argv)

    if args.command in {"add-user", "set-password", "list-users"}:
        import getpass

        from statpipe.submit import Accounts

        settings = load_settings(args.config)
        db = Database(settings.database_url)
        db.init_schema()
        accounts = Accounts(db)
        if args.command == "list-users":
            for user in accounts.list():
                print(f"{user['username']}\t{user['name']}\t{user['email']}\t{'관리자' if user['is_admin'] else ''}")
            return 0
        password = getpass.getpass("비밀번호(8자 이상): ")
        if password != getpass.getpass("비밀번호 확인: "):
            print("두 비밀번호가 다릅니다.")
            return 1
        try:
            if args.command == "add-user":
                accounts.add(args.username, password, name=args.name, email=args.email, is_admin=args.admin)
                print(f"계정을 만들었습니다: {args.username}")
            else:
                accounts.set_password(args.username, password)
                print(f"비밀번호를 바꿨습니다: {args.username}")
        except ValueError as error:
            print(error)
            return 1
        return 0

    if args.command == "web":
        from statpipe.web import serve

        serve(args.config, args.host, args.port)
        return 0

    if args.command == "init-db":
        settings = load_settings(args.config)
        db = Database(settings.database_url)
        db.init_schema()
        # Superset 등 외부 화면이 바로 쓸 수 있게 연결표·기준 연도도 함께 넣는다.
        db.sync_registry(Registry.load(settings.registry).entries)
        db.set_settings({"target_year": settings.validation.resolved_target_year(), "deadline": settings.season.deadline})
        print(f"DB 준비 완료: {settings.database_url}")
        return 0
    if args.command == "check-api":
        settings = load_settings(args.config)
        ok = YearbookClient(settings.yearbook_api).health()
        print(("연결됨: " if ok else "연결 안 됨: ") + settings.yearbook_api.base_url)
        return 0 if ok else 1
    if args.command == "test-mail":
        return _test_mail(args)
    if args.command == "hwpx":
        from pathlib import Path
        from statpipe import hwpx
        for stat in hwpx.parse(Path(args.path).read_bytes()):
            shapes = ", ".join(f"{len(t.rows)}행×{t.width}열" for t in stat.tables) or "표 없음"
            print(f"{stat.code:10} {stat.title} | 기준일 {stat.base_date or '-'} | 단위 {stat.unit or '-'} | {shapes}"
                  f" | {stat.department} {stat.officer} | 메모 {len(stat.memos)}")
        return 0
    if args.command == "build-upload":
        from datetime import date
        from pathlib import Path
        from statpipe import hwpx, upload
        settings = load_settings(args.config)
        stats = [s for p in args.hwpx for s in hwpx.parse(Path(p).read_bytes())]
        uploads = []
        for item in args.system:
            path = Path(item)
            targets = sorted(path.iterdir()) if path.is_dir() else [path]
            uploads += [(t.name, t.read_bytes()) for t in targets if t.suffix.lower() in (".xls", ".xlsx", ".zip")]
        files, problems = upload.read_system_files(uploads)
        data, results = upload.build_package(stats, files, target_year=args.year, problems=problems)
        out = Path(args.out) if args.out else settings.runs.parent / f"업로드파일_{date.today():%Y%m%d}.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        for r in results:
            print(f"[{r.status}] {r.code} {r.title} → {r.file_name} {r.kind} 추가 {r.added}행")
            for w in r.warnings:
                print(f"    - {w}")
        for p in problems:
            print(f"[읽지 못함] {p}")
        print(f"결과: {out}")
        return 0
    if args.command == "export-bulk":
        from datetime import date
        from pathlib import Path
        from statpipe import bulk, status
        settings = load_settings(args.config)
        db = Database(settings.database_url)
        db.init_schema()
        registry = Registry.load(settings.registry)
        rows = status.compute(db, registry, settings.validation.resolved_target_year())
        data, order = bulk.build(db, registry, args.codes or None, stat_rows=rows)
        out = Path(args.out) if args.out else settings.runs.parent / f"일괄등록_{date.today():%Y%m%d}.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        print(f"일괄등록 파일 {len(order)}건 → {out}")
        return 0

    pipeline = open_pipeline(args.config, getattr(args, "run_id", None))
    result = pipeline.run_all() if args.command == "run" else pipeline.run_step(args.name)
    print(f"실행 ID: {pipeline.run_id} · 실행 폴더: {pipeline.run_dir}")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


def _test_mail(args) -> int:
    import smtplib
    from datetime import datetime
    from pathlib import Path
    from statpipe.notify import compose, deliver

    mail = load_settings(args.config).mail
    recipients = args.to or list(mail.admin)
    print(f"서버 {mail.smtp_host}:{mail.smtp_port} (TLS {'사용' if mail.use_tls else '안 함'}) · 계정 {mail.username or '(없음)'}")
    if not mail.enabled or not mail.smtp_host:
        print("[mail] enabled = true 와 smtp_host 를 먼저 설정하세요.")
        return 1
    if mail.username and not mail.password:
        print(f"환경변수 {mail.password_env} 가 비어 있습니다. 같은 터미널에서 export 한 뒤 다시 실행하세요.")
        return 1
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    body = (f"통계수집·검수 시스템의 메일 발송 시험입니다.\n\n보낸 시각: {now}\n"
            f"메일 서버: {mail.smtp_host}:{mail.smtp_port}\n\n이 메일이 보이면 알림·독촉 메일도 정상 발송됩니다.\n")
    message = compose("[통계수집·검수] 메일 발송 시험", body, sender=mail.sender, recipients=recipients, attachments=[])
    try:
        deliver([message], mail, Path("."))
    except smtplib.SMTPAuthenticationError as exc:
        print(f"로그인 실패({exc.smtp_code}): 앱 비밀번호, 그리고 네이버 메일 환경설정의 'IMAP/SMTP 사용함'을 확인하세요.")
        return 1
    except (smtplib.SMTPException, OSError) as exc:
        print(f"발송 실패: {type(exc).__name__}: {exc}")
        return 1
    print("발송 완료 → " + ", ".join(recipients))
    return 0


if __name__ == "__main__":
    sys.exit(main())
