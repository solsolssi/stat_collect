-- Superset(및 기타 BI)에서 바로 쓰는 조회용 뷰. SQLite·PostgreSQL 공용.
-- 프로그램이 실행될 때마다 지웠다가 다시 만든다(뷰 정의를 고쳐도 자동 반영).

-- 통계별 제출 현황: 연결표의 통계마다 이번 시즌 상태 (프로그램의 status.py 규칙과 같다)
CREATE VIEW v_stat_status AS
WITH settings AS (
    SELECT MAX(CASE WHEN key = 'target_year' THEN value END) AS target_year,
           MAX(CASE WHEN key = 'deadline' THEN value END) AS deadline
    FROM pipeline_settings
),
ranked AS (
    SELECT tr.*,
           ROW_NUMBER() OVER (PARTITION BY yearbook_code ORDER BY processed_at DESC, run_id DESC) AS rn
    FROM table_results tr
    WHERE yearbook_code IS NOT NULL AND yearbook_code <> ''
),
last_result AS (
    SELECT * FROM ranked WHERE rn = 1
),
latest AS (
    SELECT yearbook_code, MAX(period) AS latest_period, COUNT(*) AS value_count
    FROM observations GROUP BY yearbook_code
),
has_target AS (
    SELECT DISTINCT o.yearbook_code
    FROM observations o, settings s
    WHERE o.period = s.target_year
)
SELECT
    r.yearbook_code,
    r.title,
    r.chapter,
    r.sheet_name,
    r.owner_email,
    CASE
        WHEN lr.action = '보류' THEN '보류(수정 필요)'
        WHEN ht.yearbook_code IS NOT NULL AND lr.action = '적재' AND lr.status = '확인 필요' THEN '제출 완료(확인 필요)'
        WHEN ht.yearbook_code IS NOT NULL THEN '제출 완료'
        ELSE '미제출'
    END AS state,
    CASE
        WHEN lr.action = '보류' THEN 2
        WHEN ht.yearbook_code IS NOT NULL AND lr.action = '적재' AND lr.status = '확인 필요' THEN 3
        WHEN ht.yearbook_code IS NOT NULL THEN 4
        ELSE 1
    END AS state_order,
    CASE WHEN ht.yearbook_code IS NOT NULL AND (lr.action IS NULL OR lr.action <> '보류') THEN 1 ELSE 0 END AS is_done,
    s.target_year,
    s.deadline,
    l.latest_period,
    COALESCE(l.value_count, 0) AS value_count,
    lr.run_id AS last_run_id,
    lr.file_name AS last_file,
    lr.status AS last_result,
    lr.errors AS last_errors,
    lr.warnings AS last_warnings,
    lr.processed_at AS last_processed_at
FROM stat_registry r
CROSS JOIN settings s
LEFT JOIN last_result lr ON lr.yearbook_code = r.yearbook_code
LEFT JOIN latest l ON l.yearbook_code = r.yearbook_code
LEFT JOIN has_target ht ON ht.yearbook_code = r.yearbook_code;

-- 실행 날짜 (실행별 첫 처리 시각)
CREATE VIEW v_run_dates AS
SELECT run_id,
       MIN(processed_at) AS processed_at,
       SUBSTR(MIN(processed_at), 1, 10) AS run_date
FROM table_results
GROUP BY run_id;

-- 검증 항목 + 규칙 이름 + 실행 날짜 + 장(章)
CREATE VIEW v_issues AS
SELECT
    i.run_id,
    d.run_date,
    i.file_name,
    i.sheet_name,
    i.yearbook_code,
    r.title,
    r.chapter,
    r.owner_email,
    i.row_no,
    i.column_name,
    i.rule_id,
    CASE i.rule_id
        WHEN 'R00' THEN '범위 밖 시트'
        WHEN 'R01' THEN '머리글 오류'
        WHEN 'R02' THEN '기준년도 형식'
        WHEN 'R03' THEN '중복'
        WHEN 'R04' THEN '숫자 아님'
        WHEN 'R05' THEN '빈 칸'
        WHEN 'R06' THEN '음수'
        WHEN 'R07' THEN '최신 연도'
        WHEN 'R08' THEN '전년 대비 증감'
        WHEN 'R09' THEN '과거 값 변경'
        WHEN 'R10' THEN '항목 구성 변경'
        WHEN 'R11' THEN '합계 불일치'
        WHEN 'R12' THEN '연결표 미등록'
        WHEN 'R13' THEN '파일 읽기 실패'
        ELSE i.rule_id
    END AS rule_name,
    i.severity,
    i.message
FROM validation_issues i
LEFT JOIN v_run_dates d ON d.run_id = i.run_id
LEFT JOIN stat_registry r ON r.yearbook_code = i.yearbook_code;

-- 적재된 값 (연도는 숫자로) — 통계별 추이 차트용
CREATE VIEW v_observations AS
SELECT
    o.yearbook_code,
    r.title,
    r.chapter,
    r.unit,
    CAST(o.period AS INTEGER) AS year,
    o.item,
    o.value_num,
    o.value_text,
    o.loaded_at
FROM observations o
LEFT JOIN stat_registry r ON r.yearbook_code = o.yearbook_code;

-- 실행별 요약 — 일별 처리량·오류 추이 차트용
CREATE VIEW v_run_summary AS
SELECT
    t.run_id,
    d.run_date,
    COUNT(DISTINCT t.file_name) AS files,
    COUNT(*) AS tables,
    SUM(CASE WHEN t.action = '적재' THEN 1 ELSE 0 END) AS loaded_tables,
    SUM(CASE WHEN t.action = '보류' THEN 1 ELSE 0 END) AS held_tables,
    SUM(CASE WHEN t.action = '적재 안 함' THEN 1 ELSE 0 END) AS skipped_tables,
    SUM(t.errors) AS errors,
    SUM(t.warnings) AS warnings
FROM table_results t
LEFT JOIN v_run_dates d ON d.run_id = t.run_id
GROUP BY t.run_id, d.run_date;

-- 값 수정 이력 + 통계명
CREATE VIEW v_revisions AS
SELECT
    v.yearbook_code,
    r.title,
    v.period,
    v.item,
    v.old_value_text,
    v.new_value_text,
    v.run_id,
    SUBSTR(v.changed_at, 1, 10) AS changed_date
FROM observation_revisions v
LEFT JOIN stat_registry r ON r.yearbook_code = v.yearbook_code
