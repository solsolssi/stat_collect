"""한글 원고(.hwpx) 읽기 + 통합개방관리시스템 업로드 파일 만들기 시험.

시험 자료: 2026 연보 제1장 원고(그림 뺀 사본)와, 사용자가 만든 출력 양식(시스템 파일에 2025년 행을 덧붙인 .xls 8개).
출력 양식을 '시스템에서 내려받은 파일'로 넣으면 2025년 행을 지우고 원고로 다시 만들므로,
결과가 출력 양식과 같아야 한다(출력 양식을 손으로 만들며 생긴 차이는 따로 확인).
"""

from __future__ import annotations

import io
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

import pytest
from openpyxl import load_workbook

from statpipe import hwpx, upload

FIX = Path(__file__).parent / "fixtures" / "upload"
HWPX = FIX / "1장_정부조직_원고.hwpx"


@pytest.fixture(scope="module")
def stats():
    return {s.code: s for s in hwpx.parse(HWPX.read_bytes())}


@pytest.fixture(scope="module")
def built(stats):
    files, problems = upload.read_system_files([(p.name, p.read_bytes()) for p in sorted(FIX.glob("*.xls"))])
    assert not problems
    data, results = upload.build_package(list(stats.values()), files)
    return {f.file_name: f for f in files}, data, {r.code: r for r in results}


def rows_of(result, system):
    ws = load_workbook(io.BytesIO(result.output)).active
    return [list(r) for r in ws.iter_rows(values_only=True)][len(system.header):]


def same(a, b):
    return [("" if v is None else v) for v in a] == [("" if v is None else v) for v in b]


def test_reads_meta_tables_contacts_and_memos(stats):
    assert set(stats) >= {"1-1-1-1", "1-1-1-2", "1-1-1-3", "1-1-1-4", "1-1-1-5", "1-1-2", "1-1-3", "1-1-4", "1-1-5"}
    s = stats["1-1-1-2"]
    assert (s.title, s.base_date, s.target_year, s.unit) == ("정부조직 변천", "2025-12-31", 2025, "개")
    assert (s.department, s.position, s.officer, s.phone) == ("조직기획과", "주무관", "김일표", "044-205-2315")
    assert s.source.startswith("정부조직관리정보시스템")
    last = [c.text() for c in s.tables[0].rows[-1]]
    assert last == ["2025", "19", "6", "18", "8"]           # 메모('수치변경')는 값에서 빠진다
    assert any("수치변경" in m for m in s.memos)
    assert stats["1-1-1-1"].title == "정부 조직도" and not stats["1-1-1-1"].tables
    assert len(stats["1-1-1-3"].tables[0].rows) == 70        # 페이지가 넘어간 표를 이어 붙임
    assert len(stats["1-1-1-4"].tables) == 2                  # 2018년까지와 2019년 이후 구조가 다름
    row = [c.text() for c in stats["1-1-3"].tables[0].rows[0]]
    assert row[1] == "해양안전심판원(중앙·지방) * 동해·부산·목포·인천"   # 영문은 빼고, 줄바꿈 '(' 은 붙인다
    assert row[3] == "원장 5명(고위공무원)"


def test_year_tables_match_the_output_form(built):
    systems, _, results = built
    for code, name in [("1-1-1-2", "정부조직 변천.xls"), ("1-1-5", "행정기관 위원회.xls"),
                       ("1-1-1-4", "중앙행정기관 연도별 하부기구(보조_보좌기관).xls")]:
        r = results[code]
        assert r.status == "만듦" and r.kind == "연도형" and r.added == 1
        produced = rows_of(r, systems[name])
        assert len(produced) == len(systems[name].rows)
        assert all(same(a, b) for a, b in zip(produced, systems[name].rows)), code
    assert any("독립형" in w and "0" in w for w in results["1-1-5"].warnings)       # 원고에 없는 열
    assert any("2024년 보좌" in w for w in results["1-1-1-4"].warnings)              # 과거 연도 차이는 알리기만


def test_subtotals_and_two_row_header(built):
    systems, _, results = built
    system = systems["중앙행정기관 연도별 하부기구(보조_보좌기관).xls"]
    row = rows_of(results["1-1-1-4"], system)[-1]
    assert row[:4] == ["2025", 84, 46, 38] and row[13] == 44          # 소계 = 묶음 합
    ws = load_workbook(io.BytesIO(results["1-1-1-4"].output)).active
    merged = {str(m) for m in ws.merged_cells.ranges}
    assert {"A1:A2", "B1:D1", "N1:Q1"} <= merged


def test_item_tables_and_history_table(built):
    systems, _, results = built
    r = results["1-1-4"]
    assert r.kind == "항목형" and r.added == 6
    produced = rows_of(r, systems["특별지방행정기관.xls"])
    assert produced[-6] == ["2025", "계", 5078, 257, 4821]
    assert produced[-2][1] == "현업행정기관" and any("협업행정기관" in w for w in r.warnings)   # 비슷해도 바꾸지 않고 알림
    r = results["1-1-2"]
    labels = [row[1] for row in rows_of(r, systems["부속기관.xls"])[-6:]]
    assert labels == ["계", "시험연구기관", "교육훈련기관", "문화기관", "의료기관", "기타행정기관"]   # 줄임말은 시스템 이름으로
    r = results["1-1-1-3"]
    assert r.kind == "연혁형" and r.added == 1
    last = rows_of(r, systems["정부조직 변천 내용.xls"])[-1]
    assert last[:3] == ["2025", "2025.10.1.", 0] and last[-1].startswith("* 정부조직개편\n1)산업통상자원부")
    assert any("'대'" in w for w in r.warnings)                       # 이름이 달라 위치로 맞춘 열
    r = results["1-1-1-5"]
    assert r.added == 51 and rows_of(r, systems["중앙행정기관별 하부기구(보조_보좌기관).xls"])[0][:3] == [1, "2025", "기획재정부"]


def test_package_has_files_and_order_sheet(built):
    _, data, results = built
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "00_업로드_순서표.xlsx" in names and "정부조직 변천.xlsx" in names
    assert results["1-1-1-1"].status.startswith("표 없음")


def test_rerun_on_produced_file_is_stable(built, stats):
    systems, _, results = built
    again = upload.read_system_file("정부조직 변천.xlsx", results["1-1-1-2"].output)
    second = upload.build_one(again, stats["1-1-1-2"])
    assert second.replaced == 1 and second.added == 1
    assert rows_of(second, again) == rows_of(results["1-1-1-2"], systems["정부조직 변천.xls"])


# ---- 웹: 원고 제출 → 관리자가 업로드 파일 만들기 ---------------------------------------
def multipart(fields: list[tuple[str, str | None, bytes]]) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = b""
    for name, filename, data in fields:
        disp = f'form-data; name="{name}"' + (f'; filename="{filename}"' if filename else "")
        body += f"--{boundary}\r\nContent-Disposition: {disp}\r\n\r\n".encode("utf-8") + data + b"\r\n"
    return body + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def test_web_hwpx_submit_and_build(tmp_path):
    import threading
    from http.server import ThreadingHTTPServer

    from statpipe.config import load_settings
    from statpipe.web import App, make_handler
    from tests.test_status import setup

    env = setup(tmp_path)
    settings = load_settings(env / "config" / "settings.toml")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(settings)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        body, ctype = multipart([("file", HWPX.name, HWPX.read_bytes())])
        req = urllib.request.Request(base + "/submit", data=body, headers={"Content-Type": ctype})
        with urllib.request.urlopen(req) as resp:
            page = resp.read().decode("utf-8")
        assert "한글 원고 제출 결과" in page and "정부조직 변천" in page and "수치변경" in page

        fields = [("system", p.name, p.read_bytes()) for p in sorted(FIX.glob("*.xls"))] + [("year", None, b"")]
        body, ctype = multipart(fields)                       # 원고를 따로 안 올리면 제출된 원고를 쓴다
        req = urllib.request.Request(base + "/export/hwpx", data=body, headers={"Content-Type": ctype})
        with urllib.request.urlopen(req) as resp:
            page = resp.read().decode("utf-8")
        assert "업로드 파일" in page and "정부조직 변천.xlsx" in page
        link = page.split('href="/export/download/')[1].split('"')[0]
        with urllib.request.urlopen(base + "/export/download/" + link) as resp:
            names = zipfile.ZipFile(io.BytesIO(resp.read())).namelist()
        assert "부속기관.xlsx" in names
    finally:
        server.shutdown()
