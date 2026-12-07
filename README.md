# 통계수집·검수 파이프라인 (statpipe)

통계별 제출 엑셀을 매일 새벽 자동으로 **수집 → 변환 → 검증 → 알림 → 적재**하는 프로그램입니다.
Airflow가 다섯 단계를 순서대로 실행하고, 숫자 검수는 자체 규칙과 검수 보조 프로그램(statyearbook-)을 함께 씁니다.

> 이번 범위: **시트1형** 표만 처리합니다 — 첫 열이 `기준년도`이고 나머지 열이 숫자 항목인 시트
> (예: 「그림4-1. 정부조직 변천」). 연도 열이 하나 더 있거나 `비고` 같은 설명 열이 있는 **시트2형**
> (예: 「정부조직 변천 내용」)은 '건너뜀'으로 표시만 하고 적재하지 않습니다.

## 다섯 단계

| 단계 | 하는 일 | 결과 (실행 폴더 `data/runs/<실행ID>/`) |
|---|---|---|
| ① 수집 | 제출 폴더에서 새 엑셀을 찾음. 내용이 같은 파일(해시)은 다시 처리하지 않음 | `collected.json`, `input/` |
| ② 변환 | 시트마다 시트1형인지 판별하고 `기준년도 × 항목` 값으로 바꿈. 시트 이름으로 연보 표 번호를 찾음 | `tables.json` |
| ③ 검증 | 기본 규칙 R01~R13 실행. 설정하면 검수 보조 프로그램에도 보내 합계·비율·증감률·이상치·메타정보 검수 | `validated.json`, `검수프로그램_리포트_*.zip` |
| ④ 알림 | 오류 목록·제출 현황(미제출·보류)을 만들어 관리자와 통계 담당자에게 메일, 마감 전 독촉. 메일이 꺼져 있으면 `outbox/*.eml`로 저장 | `오류목록.csv`, `제출현황.csv`, `요약.txt`, `outbox/` |
| ⑤ 적재 | '오류 의심'이 없는 표를 DB에 넣음. 이미 있던 값이 바뀌면 수정 이력을 남김. 원본은 보관 폴더로 이동 | DB, `result.json`, `data/archive/<실행ID>/<상태>/` |

### 검증 규칙

| 규칙 | 내용 | 등급 |
|---|---|---|
| R01 | 머리글 빈 칸·중복 항목 | 오류 의심 |
| R02 | 기준년도가 네 자리 연도가 아님 | 오류 의심 |
| R03 | 같은 기준년도가 두 번 / 같은 연보 표가 여러 파일로 들어옴 | 오류 의심 |
| R04 | 숫자가 아닌 값 (`-`, `…`, `x`는 허용) | 오류 의심 |
| R05 | 빈 칸 | 확인 필요 |
| R06 | 음수 | 확인 필요 |
| R07 | 최신 연도 자료 없음 / 기대보다 앞선 연도 | 오류 의심 / 확인 필요 |
| R08 | 최신 연도의 전년 대비 증감률이 기준(기본 ±30%) 초과 | 확인 필요 |
| R09 | 이미 적재된 과거 연도 값이 바뀜 | 확인 필요 |
| R10 | 항목(열) 구성이 지난번 적재와 다름 | 확인 필요 |
| R11 | 연결표의 합계 규칙 불일치 (예: `계=남+여`) | 오류 의심 |
| R12 | 연결표에 없는 시트 (적재 안 함) | 확인 필요 |
| R13 | 엑셀 파일을 열 수 없음 | 오류 의심 |
| R00 | 시트2형 등 범위 밖 시트 (적재 안 함) | 참고 |

적재 기준: '오류 의심'이 하나라도 있는 표는 **보류**, '확인 필요'만 있으면 적재합니다
(`load_on_warning = false`로 바꾸면 이것도 보류).

## 설치와 시험 실행

```bash
cd stat-collect-pipeline
python -m pip install -r requirements.txt
python -m pytest tests -q              # 시험 (실제 일괄등록 파일 4._정부조직.xlsx 사용)

python -m statpipe init-db             # DB 만들기 (기본: data/statpipe.db, SQLite)
cp tests/fixtures/4._정부조직.xlsx data/inbox/
python -m statpipe run                 # 다섯 단계를 한 번에
```

한 단계만 다시 돌리기: `python -m statpipe step notify --run-id 20261207-020000-abc123`

## 현황 확인 웹페이지

```bash
python -m statpipe web                  # http://127.0.0.1:8050
python -m statpipe web --host 0.0.0.0   # 같은 망의 다른 PC에서도 접속 (로그인 기능 없음)
```

추가 설치 없이 파이썬 표준 기능만으로 도는 읽기 전용 화면입니다.

- **제출 현황** `/` — 연결표의 통계마다 미제출 / 보류(수정 필요) / 제출 완료(확인 필요) / 제출 완료, 마감 D-day, CSV 내려받기
- **실행 기록** `/runs` — 매일 실행별 파일·표·적재·검증 건수, 상세에서 표별 결과·검증 항목·요약·첨부 파일
- **통계 상세** `/stat/<표 번호>` — 적재된 값(연도 × 항목), 최근 검증 항목, 값 수정 이력, 제출 이력

## 자료 제출 웹페이지

담당자가 엑셀을 직접 올리는 화면입니다. 현황 웹페이지와 같은 프로그램입니다.

```bash
python -m statpipe add-user hong --name 홍길동 --email hong@기관.go.kr   # 계정 만들기(비밀번호는 입력창에서)
python -m statpipe add-user admin --name 관리자 --admin                 # 모든 제출 이력을 보는 관리자
python -m statpipe web --host 0.0.0.0                                  # 다른 PC에서 http://<이 PC 주소>:8050/submit
```

- 계정이 하나라도 있으면 모든 화면에 로그인이 필요합니다. 비밀번호는 해시로만 저장됩니다.
- 계정의 메일 주소가 연결표 `owner_email`과 같으면 '내 담당 통계'와 상태가 보입니다.
- 올린 파일은 제출 폴더에 `날짜시각_아이디_원래이름`으로 저장되고, **그 자리에서 미리 검증 결과**를 보여줍니다(DB에는 쓰지 않음).
  실제 적재는 정기 실행(Airflow) 때입니다. 같은 내용의 파일은 한 번만 들어갑니다.
- 비밀번호 바꾸기: `python -m statpipe set-password 아이디`, 계정 목록: `python -m statpipe list-users`

## Superset 대시보드

현황 화면을 Superset(에어비앤비가 만든 오픈소스 BI)으로 보려면 `superset/` 폴더를 씁니다.

```bash
bash superset/setup_superset.sh     # 처음 한 번: 별도 가상환경에 Superset 6.1.0 설치, 관리자 계정, DB 연결 등록
bash superset/run_superset.sh       # 실행 → http://127.0.0.1:8088
```

프로그램은 실행할 때마다 DB에 조회용 뷰(`v_stat_status`, `v_issues`, `v_run_summary`, `v_observations`, `v_revisions`)와
연결표 사본(`stat_registry`)을 만들어 두므로, Superset은 DB만 보고 제출 현황·검증 추이·값 추이를 그릴 수 있습니다.
차트·대시보드 구성은 [superset/대시보드_구성안.md](superset/대시보드_구성안.md)를 따르세요.

## 제출 현황과 마감 독촉

`[season] deadline`에 마감일을 넣으면:

- 요약 메일에 D-day와 미제출·보류 통계 목록, `제출현황.csv`가 붙습니다.
- 시즌 중에는 새 파일이 없는 날에도 관리자에게 현황 메일이 갑니다.
- 마감 7·3·1일 전(`reminder_days`)에 미제출·보류 통계 담당자에게 독촉 메일이 갑니다.

한 시즌 운영 절차는 [docs/운영가이드.md](docs/운영가이드.md)에 있습니다.

## 설정 (`config/settings.toml`)

- `paths.inbox`: 제출 폴더. 운영에서는 공유폴더 경로로 바꿉니다.
- `database.url`: 시험은 SQLite, 운영은 `postgresql://...` (`pip install psycopg[binary]` 필요). 환경변수 `STATPIPE_DATABASE_URL`이 있으면 그 값이 우선합니다.
- `validation.target_year`: 최신 자료 연도. 0이면 실행일 기준 전년도.
- `yearbook_api`: 검수 보조 프로그램 연동. 프로그램을 켠 뒤 `enabled = true`, `python -m statpipe check-api`로 연결을 확인합니다.
- `season`: 마감일·독촉 시점.
- `mail`: SMTP 설정. 비밀번호는 환경변수(`STATPIPE_SMTP_PASSWORD`)로만 받습니다.

## 통계 연결표 (`config/registry.csv`)

제출 엑셀에는 연보 표 번호가 없으므로, **시트 이름 → 연보 표 번호**를 여기서 연결합니다.
통계 300여 개분을 한 번 만들어 두면 매년 그대로 씁니다.

| 열 | 내용 | 예 |
|---|---|---|
| sheet_name | 제출 엑셀의 시트 이름 (공백 차이는 무시) | 그림4-1. 정부조직 변천 |
| yearbook_code | 연보 표 번호 | 1-1-1-2 |
| title, unit, base_date, source | 검수 프로그램에 함께 보낼 메타정보 | 정부조직 변천, - |
| owner_email | 오류를 받을 통계 담당자 | |
| growth_threshold | 이 통계만 다른 증감률 기준 (비우면 기본값) | 0.5 |
| total_rule | 합계 규칙. 여러 개는 `;` | 계=남+여 |

## 검수 보조 프로그램 연동

통과 대상 표를 검수 프로그램의 '완성 연보 엑셀' 형식(메타데이터 줄 + `표` 줄 + 본문)으로 묶어
`POST /api/imports`로 올리고 `POST /api/validation/jobs`로 검수한 뒤 결과 리포트(zip)를 받아 메일에 첨부합니다.
만든 엑셀이 검수 프로그램의 실제 해석기로 읽히는지는 시험에서 확인합니다:

```bash
STATYEARBOOK_BACKEND=/경로/statyearbook-/backend python -m pytest tests -q
```

연동이 실패해도(프로그램이 꺼져 있는 등) 기본 검증 결과로 알림·적재는 계속되고, 요약에 실패 사유가 남습니다.
매번 검수 프로그램에 '자동수집 검증 <실행ID>' 연보가 하나씩 생기므로, 쌓이는 게 싫으면 `delete_report_after = true`로 둡니다.

## Airflow

`dags/stat_collect_dag.py`를 Airflow `dags` 폴더에 복사(또는 연결)하고 환경변수 `STATPIPE_HOME`에 이 폴더 경로를 넣습니다.
매일 02:00(한국 시간)에 `collect → transform → validate → notify → load` 작업이 순서대로 돌고,
실패한 작업만 다시 실행할 수 있습니다. Airflow 2.4 이상과 3.x에서 동작하도록 작성했습니다.
Airflow 없이 운영 PC에서 먼저 써 보려면 작업 스케줄러(cron)로 `python -m statpipe run`을 걸어도 됩니다.

## 남은 일

- 시트2형(연혁·설명문 표) 지원
- 통계 300여 개분 연결표 작성
- 일괄등록 파일 생성(⑤)과 등록값 대조(⑦): 적재된 값으로 같은 형식의 엑셀을 써내면 됨 (이번 범위 밖)
