-- 통계수집·검수 파이프라인 적재 DB (SQLite·PostgreSQL 공용)

-- 처리한 제출 파일. 같은 내용(해시)의 파일은 다시 처리하지 않는다.
CREATE TABLE IF NOT EXISTS submission_files (
    file_hash     TEXT PRIMARY KEY,
    file_name     TEXT NOT NULL,
    run_id        TEXT NOT NULL,
    status        TEXT NOT NULL,      -- 적재 / 일부 적재 / 보류 / 건너뜀
    processed_at  TEXT NOT NULL
);

-- 연보 표별 현재 값 (표 번호 × 기준년도 × 항목)
CREATE TABLE IF NOT EXISTS observations (
    yearbook_code     TEXT NOT NULL,
    period            TEXT NOT NULL,
    item              TEXT NOT NULL,
    value_text        TEXT,
    value_num         DOUBLE PRECISION,
    source_file_hash  TEXT,
    run_id            TEXT,
    loaded_at         TEXT,
    PRIMARY KEY (yearbook_code, period, item)
);

-- 이미 적재된 값이 바뀐 이력
CREATE TABLE IF NOT EXISTS observation_revisions (
    yearbook_code   TEXT NOT NULL,
    period          TEXT NOT NULL,
    item            TEXT NOT NULL,
    old_value_text  TEXT,
    new_value_text  TEXT,
    run_id          TEXT,
    changed_at      TEXT
);

-- 표별 마지막 항목(열) 구성. 구성이 바뀌면 검증에서 알린다.
CREATE TABLE IF NOT EXISTS table_structures (
    yearbook_code  TEXT PRIMARY KEY,
    sheet_name     TEXT,
    columns_json   TEXT NOT NULL,
    updated_at     TEXT
);

-- 실행별 검증 결과
CREATE TABLE IF NOT EXISTS validation_issues (
    run_id         TEXT NOT NULL,
    file_name      TEXT,
    sheet_name     TEXT,
    yearbook_code  TEXT,
    row_no         INTEGER,
    column_name    TEXT,
    rule_id        TEXT,
    severity       TEXT,
    message        TEXT
);

-- 실행별·표별 처리 결과 (미제출·보류 현황 계산에 쓴다)
CREATE TABLE IF NOT EXISTS table_results (
    run_id         TEXT NOT NULL,
    file_name      TEXT,
    sheet_name     TEXT,
    yearbook_code  TEXT,
    status         TEXT,      -- 정상 / 확인 필요 / 오류 의심 / 건너뜀
    action         TEXT,      -- 적재 / 보류 / 적재 안 함
    errors         INTEGER,
    warnings       INTEGER,
    processed_at   TEXT
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id        TEXT PRIMARY KEY,
    finished_at   TEXT,
    summary_json  TEXT
);

-- 연결표(config/registry.csv) 사본. 실행할 때마다 CSV 내용으로 다시 채운다 (Superset에서 미제출 계산용).
CREATE TABLE IF NOT EXISTS stat_registry (
    yearbook_code     TEXT PRIMARY KEY,
    sheet_name        TEXT,
    title             TEXT,
    chapter           TEXT,
    unit              TEXT,
    owner_email       TEXT,
    growth_threshold  DOUBLE PRECISION,
    synced_at         TEXT
);

-- 실행 시점의 설정값 (target_year, deadline)
CREATE TABLE IF NOT EXISTS pipeline_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT
)
;

-- 제출 웹페이지 계정 (비밀번호는 PBKDF2 해시만 저장)
CREATE TABLE IF NOT EXISTS web_users (
    username       TEXT PRIMARY KEY,
    name           TEXT,
    email          TEXT,
    password_hash  TEXT NOT NULL,
    is_admin       INTEGER DEFAULT 0,
    created_at     TEXT
);

CREATE TABLE IF NOT EXISTS web_sessions (
    token       TEXT PRIMARY KEY,
    username    TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

-- 웹으로 들어온 제출과 그 자리의 미리 검증 결과
CREATE TABLE IF NOT EXISTS web_submissions (
    id             INTEGER PRIMARY KEY,
    submitted_at   TEXT NOT NULL,
    username       TEXT NOT NULL,
    original_name  TEXT NOT NULL,
    stored_name    TEXT NOT NULL,
    file_hash      TEXT NOT NULL,
    tables         INTEGER,
    errors         INTEGER,
    warnings       INTEGER,
    result_json    TEXT
)
;

-- 보낸 메일 기록 (현황 화면의 '독촉 메일 보내기' 버튼 등)
CREATE TABLE IF NOT EXISTS mail_log (
    sent_at     TEXT NOT NULL,
    kind        TEXT NOT NULL,      -- 수동 독촉 등
    sent_by     TEXT,
    recipients  TEXT,
    messages    INTEGER,
    detail      TEXT
)
;

-- 한글 원고(.hwpx)로 제출된 통계 (원고에서 읽은 표·메타). 업로드 파일을 만들 때 통계별 최신 것을 쓴다.
CREATE TABLE IF NOT EXISTS hwp_statistics (
    id             INTEGER PRIMARY KEY,
    submission_id  INTEGER,
    yearbook_code  TEXT NOT NULL,
    title          TEXT,
    target_year    INTEGER,
    submitted_by   TEXT,
    submitted_at   TEXT,
    data_json      TEXT
)
;

-- 제출 직후 정기 실행 요청 기록
CREATE TABLE IF NOT EXISTS trigger_log (
    id             INTEGER PRIMARY KEY,
    requested_at   TEXT NOT NULL,
    submission_id  INTEGER,
    requested_by   TEXT,
    mode           TEXT,      -- airflow / direct / off
    status         TEXT,      -- 요청함 / 실행 중 / 완료 / 실패
    detail         TEXT
)
