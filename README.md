# 통계수집·검수 (statpipe)

통계 담당자가 낸 연보 자료(엑셀, 한글 원고)를 받아 **검증하고 DB에 적재한 뒤, 제출 현황을 보여 주고 담당자에게 메일을 보내는** 프로그램입니다.

- 담당자는 웹 화면에서 파일을 올리면 그 자리에서 검증 결과를 봅니다. 제출하면 바로 검증·적재가 돌고 현황에 반영됩니다.
- 매일 새벽 2시에 Airflow가 한 번 더 전체를 확인하고, 관리자에게 현황 메일을 보냅니다.
- 오류가 의심되는 통계는 적재하지 않고 보류한 뒤, 그 통계 담당자에게 고칠 항목을 담은 메일을 보냅니다.
- 관리자는 제출 현황 화면과 Superset 대시보드를 오가며 진행 상황과 검증 결과를 봅니다.

## 목차

1. [화면](#화면)
2. [설치와 첫 실행](#설치와-첫-실행)
3. [쓰는 법: 담당자](#쓰는-법-담당자)
4. [쓰는 법: 관리자](#쓰는-법-관리자)
5. [처리 단계와 검증 규칙](#처리-단계와-검증-규칙)
6. [메일](#메일)
7. [명령어](#명령어)
8. [설정](#설정)
9. [Superset 대시보드](#superset-대시보드)
10. [Airflow](#airflow)
11. [외부 공개](#외부-공개)
12. [폴더 구조](#폴더-구조)
13. [남은 일](#남은-일)

## 화면

| 화면 | 주소 (이 PC에서) | 누가 | 하는 일 |
|---|---|---|---|
| 자료 제출 | `http://127.0.0.1:8050/submit` | 담당자 | 엑셀·한글 원고 올리기, 미리 검증 결과, 내 제출 이력 |
| 제출 현황 | `http://127.0.0.1:8050/` | 관리자 | 통계별 미제출·보류·확인 필요·완료, 담당자, 독촉 메일 보내기 |
| 실행 기록 | `http://127.0.0.1:8050/runs` | 관리자 | 실행별 파일·표·적재·검증 건수와 상세 |
| 통계 상세 | `http://127.0.0.1:8050/stat/<표 번호>` | 관리자 | 적재된 값, 최근 검증 항목, 값 수정 이력, 제출 이력 |
| 일괄등록 파일 | `http://127.0.0.1:8050/export` | 관리자 | 통합개방관리시스템에 올릴 파일 만들기 |
| Superset 대시보드 | `http://127.0.0.1:8088/superset/dashboard/statpipe/` | 관리자 | 제출 현황, 검증 품질, 값 추이 |
| Airflow | `http://127.0.0.1:8080` | 관리자 | 정기 실행 기록, 수동 실행 |

관리자로 로그인하면 웹 화면 메뉴 오른쪽에 **대시보드** 링크가 생기고, 대시보드 맨 위에는 **제출 현황 화면**으로 돌아오는 링크가 있습니다.

## 설치와 첫 실행

파이썬 3.11 이상이 필요합니다. 엑셀을 읽는 라이브러리(openpyxl, xlrd)는 `_vendor/`에 들어 있어 따로 설치하지 않아도 됩니다.

```bash
git clone https://github.com/solsolssi/stat_collect.git stat-collect-pipeline
cd stat-collect-pipeline
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python -m pytest tests -q             # 시험 (tests/fixtures 의 실제 원고·엑셀 사용)
python -m statpipe init-db            # DB 만들기 (기본: data/statpipe.db, SQLite)
```

계정을 만들고 웹 화면을 켭니다. 계정이 하나라도 있으면 모든 화면에 로그인이 필요합니다.

```bash
python -m statpipe add-user admin --name 관리자 --admin                 # 관리자 (비밀번호는 입력창에서)
python -m statpipe add-user hong --name 홍길동 --email hong@기관.go.kr   # 담당자
python -m statpipe web                                                  # http://127.0.0.1:8050
```

담당자 계정의 메일 주소를 연결표(`config/registry.csv`)의 `owner_email`과 같게 넣으면, 제출 화면에 '내 담당 통계'와 그 상태가 나옵니다.

다섯 단계를 명령으로 한 번 돌려 보려면:

```bash
cp tests/fixtures/4._정부조직.xlsx data/inbox/
python -m statpipe run
```

## 쓰는 법: 담당자

1. 받은 계정으로 `…/submit`에 로그인합니다.
2. 파일을 골라 **제출하고 미리 검증**을 누릅니다.
   - **엑셀** (.xlsx, .xlsm): 통합개방관리시스템 일괄등록 양식. 첫 열이 `기준년도`인 시트. **시트 이름을 바꾸지 마세요.** 시트 이름으로 통계를 찾습니다.
   - **한글 원고** (.hwpx): 담당 통계 페이지 또는 장 전체의 연보 원고. 표 번호·기준일·단위·표 값·담당자를 읽습니다. `.hwp`는 한글에서 'HWPX로 저장' 후 올립니다.
3. 결과 화면에서 시트(통계)별 판정을 확인합니다.
   - **오류 의심**: 적재하지 않고 보류합니다. 고쳐서 다시 내야 합니다.
   - **확인 필요**: 적재하지만, 값이 맞는지 한 번 더 봐 주세요.
4. 오류가 있으면 통계별로 '수정 요청' 메일이 옵니다. 메일에 붙은 CSV에 고칠 항목이 있습니다.

같은 내용의 파일은 한 번만 처리됩니다. 고친 파일이어야 다시 검증합니다.

## 쓰는 법: 관리자

**시즌 시작**

1. `config/registry.csv`에 이번 시즌 통계를 모두 넣습니다. 한글 원고가 제출되면 표 번호·제목·단위·담당자가 연결표와 `config/owners.csv`에 자동으로 채워집니다.
2. `config/settings.toml`에서 `[validation] target_year`(최신 자료 연도)와 `[season] deadline`(마감일)을 정합니다.
3. 메일을 쓰려면 `[mail]`을 채우고 비밀번호를 키체인에 넣은 뒤 `python -m statpipe test-mail`로 확인합니다.
4. 담당자 계정을 만들어 안내합니다.

**매일**

| 어디서 | 무엇을 |
|---|---|
| 관리자 메일 | 새벽 2시 실행의 요약 메일이 왔는지. 없으면 Airflow에서 실패한 작업 확인 |
| 제출 현황 `/` | 진행 막대와 미제출·보류 숫자. 상태를 누르면 그 상태의 통계만 보입니다 |
| 제출 현황 → 독촉 메일 보내기 | 미제출·보류 통계 담당자에게 담당자별로 한 통씩. 보내기 전에 받는 사람과 본문을 미리 봅니다 |
| 실행 기록 `/runs` | '확인 필요'(증감률 R08, 과거 값 변경 R09)가 실제 변화인지 |

**시즌 끝**

`/export`에서 적재된 값으로 통합개방관리시스템 일괄등록 파일(zip)을 만듭니다. 한글 원고와 시스템에서 내려받은 기존 파일을 함께 올리면 올해 행만 덧붙인 업로드 파일도 만들 수 있습니다.

운영 절차는 [docs/운영가이드.md](docs/운영가이드.md)에 더 자세히 있습니다.

## 처리 단계와 검증 규칙

제출 즉시 실행(`[trigger]`)과 새벽 2시 정기 실행 모두 같은 다섯 단계를 거칩니다.

| 단계 | 하는 일 | 결과 (`data/runs/<실행ID>/`) |
|---|---|---|
| ① 수집 | 제출 폴더에서 새 파일을 찾음. 내용이 같은 파일(해시)은 건너뜀 | `collected.json`, `input/` |
| ② 변환 | 시트·원고 표를 `기준년도 × 항목` 값으로 바꾸고 연결표로 표 번호를 찾음 | `tables.json` |
| ③ 검증 | 기본 규칙 R01~R13. 설정하면 검수 보조 프로그램에도 보내 합계·비율·이상치·메타정보 검수 | `validated.json`, `검수프로그램_리포트_*.zip` |
| ④ 알림 | 담당자별 수정 요청, 마감 전 독촉, 관리자 요약 메일. 메일이 꺼져 있으면 `outbox/*.eml`로 저장 | `오류목록.csv`, `제출현황.csv`, `요약.txt`, `outbox/` |
| ⑤ 적재 | '오류 의심'이 없는 표를 DB에 넣음. 바뀐 값은 수정 이력을 남김. 원본은 보관 폴더로 | DB, `result.json`, `data/archive/` |

| 규칙 | 내용 | 등급 |
|---|---|---|
| R01 | 머리글 빈 칸·중복 항목 | 오류 의심 |
| R02 | 기준년도가 네 자리 연도가 아님 | 오류 의심 |
| R03 | 같은 기준년도가 두 번 / 같은 표가 여러 파일로 들어옴 | 오류 의심 |
| R04 | 숫자가 아닌 값 (`-`, `…`, `x`는 허용, 비고 같은 글 열은 제외) | 오류 의심 |
| R05 | 빈 칸 | 확인 필요 |
| R06 | 음수 | 확인 필요 |
| R07 | 최신 연도 자료 없음 / 기대보다 앞선 연도 | 오류 의심 / 확인 필요 |
| R08 | 최신 연도의 전년 대비 증감률이 기준(기본 ±30%) 초과 | 확인 필요 |
| R09 | 이미 적재된 과거 연도 값이 바뀜 | 확인 필요 |
| R10 | 항목(열) 구성이 지난번 적재와 다름 | 확인 필요 |
| R11 | 연결표의 합계 규칙 불일치 (예: `계=남+여`) | 오류 의심 |
| R12 | 연결표에 없는 시트 (적재 안 함) | 확인 필요 |
| R13 | 파일을 열 수 없음 | 오류 의심 |
| R00 | 범위 밖 시트(연혁·설명문 등, 적재 안 함) | 참고 |

'오류 의심'이 하나라도 있는 표는 **보류**, '확인 필요'만 있으면 적재합니다. `load_on_warning = false`로 바꾸면 '확인 필요'도 보류합니다.

통계별 상태는 네 가지입니다: **미제출**, **보류(수정 필요)**, **제출 완료(확인 필요)**, **제출 완료**.

## 메일

| 메일 | 받는 사람 | 언제 | 내용 |
|---|---|---|---|
| 수정 요청 / 확인 요청 | 그 통계 담당자 | 검증에서 오류 의심·확인 필요가 나왔을 때 | 통계 하나당 한 통. 기준 연도, 파일·시트, 항목 목록, 다음에 할 일. 항목 CSV 첨부 |
| 독촉 | 미제출·보류 통계 담당자 | 마감 7·3·1일 전, 또는 현황 화면의 버튼 | 담당자당 한 통. '아직 내지 않은 통계'와 '고쳐서 다시 내야 하는 통계'를 나눠 보여 줌 |
| 요약 | 관리자 | 매 실행 | 처리 결과, 미제출·보류 목록, D-day, `제출현황.csv` |

- `hold_domains`(기본 `example.go.kr`, `example.com`) 주소로 가는 메일은 보내지 않고 `outbox/가상주소_보관/`에 남깁니다. 시험용 가상 담당자에게 메일이 나가지 않게 하는 장치입니다.
- 메일 비밀번호는 파일에 두지 않습니다. 맥에서는 `deploy/smtp_password.sh`가 키체인에서 읽어 환경변수 `STATPIPE_SMTP_PASSWORD`로 넘깁니다.

```bash
security add-generic-password -U -s statpipe-smtp -a 보내는주소@naver.com -w   # 처음 한 번
```

## 명령어

모두 `python -m statpipe <명령>` 형태입니다. `--config 경로`로 다른 설정 파일을 쓸 수 있습니다.

| 명령 | 하는 일 |
|---|---|
| `run` | 다섯 단계를 한 번에 |
| `step <단계> --run-id <ID>` | 한 단계만 다시 (`collect`, `transform`, `validate`, `notify`, `load`) |
| `init-db` | DB 표와 조회용 뷰 만들기 |
| `web [--host] [--port]` | 제출·현황 웹 화면 (기본 127.0.0.1:8050) |
| `add-user 아이디 --name 이름 --email 메일 [--admin]` | 계정 만들기 |
| `set-password 아이디` / `list-users` | 비밀번호 바꾸기 / 계정 목록 |
| `test-mail [--to 주소]` | 메일 설정 확인 |
| `check-api` | 검수 보조 프로그램 연결 확인 |
| `hwpx 원고.hwpx` | 한글 원고에서 읽은 통계 보기 |
| `export-bulk [표번호 ...] [--out 파일.zip]` | 일괄등록 파일 묶음 |
| `build-upload --hwpx 원고.hwpx --system 폴더 [--year 2025]` | 원고 + 시스템 파일 → 업로드 파일 |

## 설정

설정 파일은 `config/settings.toml`입니다. 상대 경로는 프로젝트 폴더 기준입니다.

| 칸 | 주요 값 |
|---|---|
| `[paths]` | `inbox` 제출 폴더, `runs` 실행 폴더, `archive` 보관 폴더, `registry` 연결표 |
| `[database]` | `url`. 시험은 SQLite, 운영은 `postgresql://…`(`pip install "psycopg[binary]"`). 환경변수 `STATPIPE_DATABASE_URL`이 우선 |
| `[validation]` | `target_year` 최신 자료 연도(0이면 전년도), `growth_threshold` 증감률 기준, `load_on_warning` |
| `[season]` | `deadline` 마감일, `reminder_days` 독촉 시점, `daily_summary_without_files` |
| `[yearbook_api]` | 검수 보조 프로그램 연동. `enabled`, `base_url`, `rule_keys` |
| `[mail]` | SMTP, `sender`, `admin`, `hold_domains`, `submit_url`(메일 본문의 제출 페이지 주소) |
| `[trigger]` | 제출 즉시 실행 방법. `airflow`(Airflow에 요청, 실패하면 직접), `direct`, `off`(새벽 2시에만) |
| `[web]` | `dashboard_url`, `dashboard_local_url`: 관리자 메뉴의 대시보드 링크. 127.0.0.1로 열면 로컬 주소, 밖에서 열면 공개 주소 |

**연결표** `config/registry.csv`: 제출 엑셀에는 표 번호가 없어서 **시트 이름 → 연보 표 번호**를 여기서 잇습니다.

| 열 | 내용 | 예 |
|---|---|---|
| `sheet_name` | 제출 엑셀의 시트 이름 (공백 차이는 무시) | 그림4-1. 정부조직 변천 |
| `yearbook_code` | 연보 표 번호 | 1-1-1-2 |
| `title`, `unit`, `base_date`, `source` | 제목, 단위, 기준일, 출처 | 정부조직 변천, 개 |
| `owner_email`, `owner_name`, `owner_phone` | 담당자 | |
| `growth_threshold` | 이 통계만 다른 증감률 기준 (비우면 기본값) | 0.5 |
| `total_rule` | 합계 규칙. 여러 개는 `;` | 계=남+여 |

**담당자 명단** `config/owners.csv`: 이름, 부서, 직급, 전화, 메일. 한글 원고의 담당자 줄에서 채워지고, 메일 인사말과 현황 화면의 담당자 칸에 쓰입니다.

## Superset 대시보드

```bash
bash superset/setup_superset.sh     # 처음 한 번: 별도 가상환경에 Superset 6.1.0, 관리자 계정, DB 연결
bash superset/run_superset.sh       # http://127.0.0.1:8088
```

프로그램은 DB에 조회용 뷰(`v_stat_status`, `v_issues`, `v_run_summary`, `v_observations`, `v_revisions`)와 연결표 사본(`stat_registry`)을 만들어 둡니다. Superset은 이 뷰만 봅니다. 연결표는 웹 화면을 켤 때와 한글 원고가 제출될 때 DB에 맞춰지므로 대시보드 숫자가 바로 바뀝니다.

대시보드 구성은 [superset/대시보드_구성안.md](superset/대시보드_구성안.md)를 따릅니다.

| 묶음 | 차트 |
|---|---|
| 제출 현황 | 제출 완료율, 상태별 통계 수(누적 막대), 오류 의심(최근 7일), 미제출·보류 목록 |
| 검증 품질 | 규칙별 검증 건수, 실행별 요약 |
| 통계 값 살펴보기 | 통계별 연도 추이, 값 수정 이력 |

## Airflow

`dags/stat_collect_dag.py`를 Airflow `dags` 폴더에 연결하고, 환경변수 `STATPIPE_HOME`에 이 폴더 경로를 넣습니다.

```bash
export STATPIPE_HOME=/경로/stat-collect-pipeline
ln -s $STATPIPE_HOME/dags/stat_collect_dag.py ~/airflow/dags/
bash deploy/run_airflow.sh          # airflow standalone, 메일 비밀번호를 키체인에서 읽어 넣음
```

`stat_collect_review` DAG를 켜면 매일 02:00(한국 시간)에 `collect → transform → validate → notify → load`가 돕니다. 실패한 작업만 다시 돌릴 수 있습니다. Airflow 2.4 이상과 3.x에서 동작합니다.

Airflow 없이 쓰려면 cron으로 대신합니다: `0 2 * * * cd $STATPIPE_HOME && .venv/bin/python -m statpipe run`

## 외부 공개

Tailscale Funnel로 이 PC의 화면을 https 주소로 엽니다. 포트를 열 필요는 없습니다.

```bash
bash deploy/run_web.sh              # 제출·현황 화면 (127.0.0.1:8050, 켜져 있는 동안 잠자기 방지)
bash superset/run_superset.sh       # Superset
bash deploy/open_external.sh        # Superset → https 443, 제출 화면 → https 8443
bash deploy/close_external.sh       # 닫기
```

계정 관리와 걸어 둔 보안 장치는 [deploy/외부공개_안내.md](deploy/외부공개_안내.md)에 있습니다. 공공기관 업무 자료를 개인 장비에서 공개하는 것이므로 기관 정보보안 담당자 확인을 권합니다.

## 폴더 구조

```
statpipe/          프로그램 (web.py 화면, pipeline.py 다섯 단계, validate.py 규칙, notify.py 메일, hwpx.py 한글 원고)
config/            settings.toml, registry.csv(연결표), owners.csv(담당자 명단)
sql/               schema.sql(표), views.sql(Superset 조회용 뷰)
dags/              Airflow DAG
deploy/            실행·외부 공개·메일 비밀번호 스크립트
superset/          Superset 설치·실행 스크립트, 대시보드 구성안
docs/              운영 가이드
tests/             시험과 시험용 원고·엑셀
_vendor/           openpyxl, xlrd (설치 없이 쓰도록 포함)
data/              실행 중 생기는 제출 파일·실행 결과·DB (저장소에는 올리지 않음)
```

## 남은 일

- 연혁·설명문 표(시트2형) 엑셀 지원
- 통계 300여 개분 연결표 작성
- 등록값 대조: 통합개방관리시스템에 등록된 값과 적재된 값 비교
- 기관 서버로 옮기기 (지금은 개인 맥북에서 운영)
