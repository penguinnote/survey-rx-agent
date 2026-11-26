"""근거 ID 지우기 (11/22 16부). 오케스트레이터 이유 글에 이어 처방 카드, 안내문(test_actionplan), 방문 브리핑, 돌파구 한 줄에도
근거 ID(R:표:행:문항, M:, O:, D:, I:)가 남지 않는다. 근거는 화면이 따로 붙인다."""

from __future__ import annotations

ID = "R:응답.csv#csv:6:Q9"


def test_card_text_drops_ids():
    from axagent.decide.card import Card, CardAction, strip_ids

    c = Card.model_construct(situation=f"설문({ID})에서 지연 불만", reason=f"영업 메모(M:영업메모.csv#csv:3)와 같음",
                             actions=[CardAction.model_construct(action_id="A11", line=f"발주 주기 조정({ID})")])
    strip_ids(c)
    assert c.situation == "설문에서 지연 불만" and c.reason == "영업 메모와 같음" and c.actions[0].line == "발주 주기 조정"


def test_brief_sections_drop_ids():
    from axagent.brief import visit as bv

    b = {"signals": [], "metric_change": -0.2, "orders": None, "survey": {}, "changes": [], "voices": [],
         "questions": [f"인화지가 늦게 오나요({ID})?"], "question_state": ["통과"],
         "proposals": [{"text": f"발주 주기를 같이 정하기({ID})", "source": "회사 안 사례"}], "proposal_state": ["통과"],
         "real": True, "avoid": [], "group": ""}
    text = "\n".join(x for _, xs in bv.sections(b, "S-101") for x in xs)
    assert "R:응답" not in text and "인화지가 늦게 오나요?" in text and "발주 주기를 같이 정하기 — 회사 안 사례" in text


def test_market_line_drops_ids():
    from tests.test_cases import GROUP, _links, _recorded

    from axagent.cases import market as mk

    llm = _recorded(line=[mk.OneLine(line=f"대리점마다 재고를 묻고 모자란 소모품을 미리 보내 두기({ID})", source_ids=["S1"])])
    out = mk.investigate(GROUP, llm=llm, run_id="r", guard=None, banned=[], responses=[], papers=False, check_link=_links({}))
    assert out["line"]["text"] == "대리점마다 재고를 묻고 모자란 소모품을 미리 보내 두기"
