"""낯선 파일 시험 (11/22 밤 11부). 회사 파일 형식을 흉내 낸 파일 42개를 만들어 읽기와 규칙 매핑(가상 모델 경로)이 정답과 같은지 본다."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime
from pathlib import Path


def _mod(name):
    spec = importlib.util.spec_from_file_location(name, f"scripts/{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def test_parsers_for_company_formats():
    from axagent.ingest.mapping import _number, parse_datetime
    from axagent.ingest.profile import round_label_date
    from axagent.ingest.readers import header_row

    assert parse_datetime("26/11/21") == datetime(2026, 11, 21)
    assert parse_datetime("2026.11.21") == datetime(2026, 11, 21)
    assert parse_datetime("2026년 11월") == datetime(2026, 11, 1)
    assert parse_datetime("46027").date() == date(2026, 1, 5)          # 엑셀 날짜 숫자
    assert _number("1 234 000") == 1234000 and _number("1,234,000원") == 1234000
    assert round_label_date("2026 3Q") == date(2026, 7, 1) and round_label_date("26년 3분기") == date(2026, 7, 1)
    assert round_label_date("3차") is None
    rows = [["거래처", "거래처", "주문", "", ""], ["거래처코드", "주문일자", "품목", "수량", "금액"], ["D-1", "2026-01-05", "필름", "3", "100"]]
    assert header_row(rows) == 1                                        # 병합된 두 줄 머리글은 아랫줄이 칸 이름
    normal = [["거래처코드", "주문일자", "금액"], ["D-1", "2026-01-05", "100"], ["D-1", "2026-01-06", "100"]]
    assert header_row(normal) == 0


def test_strange_files_read_and_map(tmp_path):
    make, ev = _mod("make_strange_files"), _mod("strange_eval")
    truth = make.make(tmp_path / "files")
    assert len(truth) >= 40
    rows = ev.evaluate(tmp_path / "files")
    bad = [(r["file"], r["problems"]) for r in rows if not r["ok"]]
    assert not bad, bad
