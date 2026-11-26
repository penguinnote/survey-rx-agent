import shutil

import pytest

from axagent.refdata import (
    DEFAULT_ASSETS_DIR,
    K,
    RefDataError,
    load_refdata,
    parse_bool,
    parse_number,
    split_multi,
)


# 서로 참조하는 표. 테스트가 일부만 바꿔 넣을 때 실제 표의 참조가 끼어들지 않도록 머리줄만 남긴다.
CROSS_REF_TABLES = ("cause_codebook.csv", "actions.csv", "banned_expressions.csv", "notice_templates.csv", "dormant_survey.csv")


@pytest.fixture
def assets(tmp_path):
    d = tmp_path / "assets"
    shutil.copytree(DEFAULT_ASSETS_DIR, d)
    for name in CROSS_REF_TABLES:
        header = (d / name).read_text(encoding="utf-8-sig").splitlines()[0]
        (d / name).write_text(header + "\n", encoding="utf-8")
    return d


def write(d, name, text, encoding="utf-8"):
    (d / name).write_text(text, encoding=encoding)


LEVERS = "레버 ID,이름,고객 유형,측정 지표\nL1,개인 필름 재구매,개인 고객,구매 수량\nL3,제휴처 필름 소비량,기업과 제휴처,주문 수량\n"
ACTION_HEADER = "액션 ID,이름,레버,대상 고객 유형,적용 원인 코드,코드가 채울 수치 칸,비용 발생 여부,할인 여부,실행 방식,기본 템플릿 여부,단위 비용,담당,기본 기한,성과 지표\n"


def test_real_assets_load_cleanly():
    ref = load_refdata()
    assert len(ref.levers) == 6
    assert ref.cause_codes and ref.actions and ref.banned and ref.notices and ref.short_survey
    assert ref.warnings == []
    # 코드가 쓰는 설정값이 모두 있음
    for item in K.all():
        assert item in ref.th


def test_threshold_accessors():
    th = load_refdata().th
    assert th.num(K.LINK_RATE) == 70
    assert th.ratio(K.LINK_RATE) == pytest.approx(0.7)
    assert th.ratio(K.RANDOM_SHARE) == pytest.approx(1 / 3)
    assert round(th.num(K.DEEP_CAP) * th.ratio(K.RANDOM_SHARE)) == 5
    assert th.ratio(K.SUCCESS_PRIOR) == pytest.approx(0.5)      # 11/19 (성공 수 + 1) ÷ (사례 수 + 2)
    assert th.is_forbidden(K.DISCOUNT_ONLY)


def test_changing_threshold_changes_value(assets):
    p = assets / "thresholds.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("연결률 기준,70,", "연결률 기준,60,"), encoding="utf-8")
    assert load_refdata(assets).th.ratio(K.LINK_RATE) == pytest.approx(0.6)


def test_missing_required_threshold_is_error(assets):
    p = assets / "thresholds.csv"
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("휴면 기준 기간")]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(RefDataError, match="휴면 기준 기간"):
        load_refdata(assets)


def test_non_numeric_threshold_is_error(assets):
    p = assets / "thresholds.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("연결률 기준,70,", "연결률 기준,칠십,"), encoding="utf-8")
    with pytest.raises(RefDataError, match="숫자로 읽을 수 없습니다"):
        load_refdata(assets)


def test_action_with_valid_single_lever(assets):
    write(assets, "levers.csv", LEVERS)
    write(assets, "actions.csv", ACTION_HEADER + "A01,필름 정기 발주,L3,기업과 제휴처,,수량; 금액,예,아니오,영업,아니오,\"1,000\",영업팀,14,주문 수량\n")
    ref = load_refdata(assets)
    a = ref.actions_by_id["A01"]
    assert a.lever == "L3"
    assert a.filled_fields == ["수량", "금액"]
    assert a.has_cost is True and a.is_discount is False
    assert a.unit_cost == 1000


@pytest.mark.parametrize("levers_cell,msg", [("", "하나여야"), ("L1; L3", "하나여야"), ("L9", "levers.csv에 없습니다")])
def test_action_lever_must_be_exactly_one_known(assets, levers_cell, msg):
    write(assets, "levers.csv", LEVERS)
    write(assets, "actions.csv", ACTION_HEADER + f"A01,이름,{levers_cell},,,,예,아니오,,,,,,\n")
    with pytest.raises(RefDataError, match=msg):
        load_refdata(assets)


def test_action_cause_code_must_exist_in_codebook(assets):
    write(assets, "levers.csv", LEVERS)
    write(assets, "cause_codebook.csv",
          "코드 ID,이름,선택지 문구,정의,포함 예시,헷갈리는 코드와 구분하는 기준,해당 고객 유형,연결 레버,관련 문항 ID,출처,심각도,심각도 근거\n"
          "C01,공급 지연,,인화지 공급이 늦음,,,키오스크와 사진관,L3,,,3,가정\n")
    write(assets, "actions.csv", ACTION_HEADER + "A01,이름,L3,,C99,,예,아니오,,,,,,\n")
    with pytest.raises(RefDataError, match="C99"):
        load_refdata(assets)


def test_duplicate_id_is_error(assets):
    write(assets, "levers.csv", LEVERS + "L1,중복,,\n")
    with pytest.raises(RefDataError, match="중복"):
        load_refdata(assets)


def test_missing_column_is_error(assets):
    write(assets, "levers.csv", "레버 ID,이름\nL1,개인 필름 재구매\n")
    with pytest.raises(RefDataError, match="칸이 없습니다"):
        load_refdata(assets)


def test_cp949_csv_from_excel_is_read(assets):
    (assets / "levers.csv").write_bytes(LEVERS.encode("cp949"))
    assert load_refdata(assets).levers_by_id["L3"].name == "제휴처 필름 소비량"


def test_short_survey_enums_checked(assets):
    write(assets, "dormant_survey.csv",
          "문항 ID,용도,문항,응답 유형,선택지,연결 원인 코드,선택지 원인 코드,예상 응답 시간(초)\nQ1,휴면 확인,마지막 구매는?,서술형,,,,\n")
    with pytest.raises(RefDataError, match="응답 유형"):
        load_refdata(assets)


def test_bad_regex_in_banned_expressions(assets):
    write(assets, "banned_expressions.csv", "표현,유형,적용 대상,검사 방식,대신 쓸 안내\n(할인,할인 약속,전체 출력,정규식,\n")
    with pytest.raises(RefDataError, match="정규식"):
        load_refdata(assets)


def test_errors_are_collected_not_first_only(assets):
    write(assets, "levers.csv", LEVERS + "L1,중복,,\n")
    write(assets, "dormant_survey.csv",
          "문항 ID,용도,문항,응답 유형,선택지,연결 원인 코드,예상 응답 시간(초)\nQ1,엉뚱한 용도,문항,척도,,,\n")
    with pytest.raises(RefDataError) as e:
        load_refdata(assets)
    assert len(e.value.errors) >= 2


def test_env_var_overrides_assets_dir(assets, monkeypatch):
    write(assets, "levers.csv", LEVERS)
    monkeypatch.setenv("AX_ASSETS_DIR", str(assets))
    assert len(load_refdata().levers) == 2


def test_cell_parsers():
    assert split_multi("C01; C02 / C03") == ["C01", "C02", "C03"]
    assert split_multi("") == []
    assert parse_bool("예") is True and parse_bool("X") is False and parse_bool("") is None
    with pytest.raises(ValueError):
        parse_bool("아마도")
    assert parse_number("1/3") == pytest.approx(1 / 3)
    assert parse_number("1,000") == 1000
    assert parse_number("") is None


def test_action_channel_and_customer_type_checked(assets):
    write(assets, "levers.csv", LEVERS)
    write(assets, "actions.csv", ACTION_HEADER + "A01,이름,L3,제휴처,,,예,아니오,방문,,,,,\n")
    with pytest.raises(RefDataError) as e:
        load_refdata(assets)
    msg = str(e.value)
    assert "실행 방식 '방문'" in msg and "고객 유형 '제휴처'" in msg


def test_action_due_days_and_all_accounts_type(assets):
    write(assets, "levers.csv", LEVERS)
    write(assets, "actions.csv", ACTION_HEADER + "A01,이름,L3,거래처 전체,,,아니오,아니오,본사,,,,30,\n")
    a = load_refdata(assets).actions_by_id["A01"]
    assert a.default_due_days == 30 and a.channel == "본사"


def test_empty_tables_are_warnings(assets):
    assert any("actions.csv" in w and "비어" in w for w in load_refdata(assets).warnings)


def test_missing_required_assumptions_are_warnings(assets):
    p = assets / "assumptions.csv"
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    kept = [ln for ln in lines if not ln.startswith("영업 담당 1인 월 방문 가능 횟수")]
    kept = [ln if not ln.startswith("출력 1매당 마진,") else "출력 1매당 마진,,원,,,," for ln in kept]
    p.write_text("\n".join(kept) + "\n", encoding="utf-8")
    ref = load_refdata(assets)
    assert any("영업 담당 1인 월 방문 가능 횟수" in w for w in ref.warnings)
    assert any("출력 1매당 마진" in w and "비어" in w for w in ref.warnings)


def test_segment_labels_match_refdata_customer_types():
    from axagent.refdata import CUSTOMER_TYPES
    from axagent.schemas import Segment

    assert tuple(s.label for s in Segment) == CUSTOMER_TYPES
    assert Segment.from_label("키오스크와 사진관") is Segment.KIOSK_STUDIO



def test_cause_severity_must_be_1_to_3(assets):
    write(assets, "levers.csv", LEVERS)
    write(assets, "cause_codebook.csv",
          "코드 ID,이름,선택지 문구,정의,포함 예시,헷갈리는 코드와 구분하는 기준,해당 고객 유형,연결 레버,관련 문항 ID,출처,심각도,심각도 근거\n"
          "C01,공급 지연,,인화지 공급이 늦음,,,키오스크와 사진관,L3,,,5,가정\n")
    with pytest.raises(RefDataError, match="심각도 '5'는 1, 2, 3 중 하나"):
        load_refdata(assets)
