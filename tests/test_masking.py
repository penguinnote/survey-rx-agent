import pytest

from axagent.ingest.masking import Pseudonymizer, mask_cell, mask_text, sensitive_kind


@pytest.mark.parametrize("text,gone", [
    ("연락처 010-1234-5678 로 주세요", "010-1234-5678"),
    ("연락처 01012345678", "01012345678"),
    ("매장 02-123-4567", "02-123-4567"),
    ("메일 abc.def@example.co.kr", "abc.def@example.co.kr"),
    ("주민번호 900101-1234567", "900101-1234567"),
    ("김민수님이 다시 오신대요", "김민수"),
    ("홍길동 사장님 요청", "홍길동"),
    ("성명: 이영희", "이영희"),
    ("담당자 박철수 확인", "박철수"),
])
def test_mask_text_removes_pii(text, gone):
    out = mask_text(text)
    assert gone not in out
    assert "[" in out


def test_mask_text_keeps_ordinary_text():
    s = "인화지 공급이 늦어서 불편했어요. 재구매 의향 4점"
    assert mask_text(s) == s


def test_rrn_is_not_read_as_phone():
    assert mask_text("900101-1234567") == "[주민번호]"


@pytest.mark.parametrize("col,kind", [
    ("고객명", "name"), ("성명", "name"), ("대표자", "name"), ("담당자 이름", "name"),
    ("상호", "business"), ("업체명", "business"), ("거래처명", "business"), ("매장명", "business"),
    ("주소", "address"), ("사업장 주소", "address"),
    ("고객코드", None), ("응답", None),
])
def test_sensitive_kind_by_column_name(col, kind):
    assert sensitive_kind(col) == kind


def test_pseudonymizer_is_stable_and_restorable():
    p = Pseudonymizer()
    a, b, a2 = p("행복사진관"), p("스마일포토"), p(" 행복사진관 ")
    assert a == a2 == "ACC-0001" and b == "ACC-0002"
    assert p.restore("ACC-0002") == "스마일포토"
    # 저장된 대응표로 다시 만들면 이어서 번호를 매긴다
    q = Pseudonymizer(p.mapping)
    assert q("행복사진관") == "ACC-0001" and q("새 매장") == "ACC-0003"


def test_mask_cell_by_kind():
    p = Pseudonymizer()
    assert mask_cell("홍길동", "name", p) == "[이름]"
    assert mask_cell("서울시 중구 1", "address", p) == "[주소]"
    assert mask_cell("행복사진관", "business", p) == "ACC-0001"
    assert mask_cell("010-1111-2222", None, p) == "[전화번호]"
    assert mask_cell("", "name", p) == ""


@pytest.mark.parametrize("text", ["매출 72% 하락과 담당자 변경에 따른 연락 저하", "담당자 부재로 응대가 늦음",
                                  "담당자 교체 후 주문이 줄었다"])
def test_common_words_after_role_label_are_not_names(text):
    """실제 모델 시험에서 '담당자 변경에'를 이름으로 가려 오케스트레이터 출력이 막힌 일이 있었다."""
    assert mask_text(text) == text


def test_real_names_after_role_label_are_still_masked():
    assert mask_text("담당자 박철수와 통화함") == "담당자 [이름]와 통화함"
    assert mask_text("대표자 김민수 요청") == "대표자 [이름] 요청"


def _asset_sentences():
    """오탐 시험 대상. 사람이 쓴 참조 표와 문체 가이드의 문장 전체 (이름이 하나도 없어야 하는 글)."""
    import csv
    import io
    import re

    from axagent.refdata import DEFAULT_ASSETS_DIR as A

    def rows(name):
        return list(csv.DictReader(io.StringIO((A / name).read_text(encoding="utf-8-sig"))))

    out = [(f"style_examples 좋은 예 {r['예시 ID']}", r["좋은 예"]) for r in rows("style_examples.csv")]
    for name in ("actions.csv", "notice_templates.csv", "cause_codebook.csv", "dormant_survey.csv"):
        for i, r in enumerate(rows(name), start=2):
            out += [(f"{name}:{i}:{k}", v) for k, v in r.items() if v and re.search(r"[가-힣]", v)]
    for i, line in enumerate((A / "style_guide.md").read_text(encoding="utf-8").splitlines(), start=1):
        if re.search(r"[가-힣]", line):
            out.append((f"style_guide.md:{i}", line))
    return out


def test_name_rules_do_not_fire_on_asset_sentences():
    """이름 가림 오탐 시험. 참조 표와 문체 가이드 문장에서 일반 이름 규칙이 가리는 낱말이 없어야 한다.
    새 낱말이 걸리면 그 낱말을 masking.py의 제외 목록에 넣는다 (본선 당일 회사 문서도 같은 방식으로 돌린다)."""
    from axagent.ingest.masking import mask_names

    sents = _asset_sentences()
    assert len(sents) > 400
    hits = [(where, t, mask_names(t)) for where, t in sents if mask_names(t) != t]
    assert hits == []


def test_role_nouns_with_title_are_not_names():
    assert mask_text("{거래처명} 담당자님, 행사 기록을 보면") == "{거래처명} 담당자님, 행사 기록을 보면"
    assert mask_text("관리자님께 전달") == "관리자님께 전달"
    assert mask_text("김민수님께 전달") == "[이름]님께 전달"
