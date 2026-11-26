"""④ 역할 탭(영업, MD) 화면 (설계 A-8 역할 바꾸기). 같은 응답, 다른 화면. P3 줄인 판: 탭 전환과 핵심 칸만.

표시 규칙(꼬리표, 근거 강도, 근거 창)은 브랜딩과 같다. 판매 자료가 필요한 칸은 '판매 자료 연결 시' 빈칸.
"""

from __future__ import annotations

import streamlit as st

from axagent.study import report as Rp
from axagent.study.stats import Rate, pct
from axagent.ui import theme
from axagent.ui import study_common as U

SALES_ONLY = ("구매율", "재구매율", "객단가", "판매율", "재고 소진율", "초도 수량")


def _rates(m: dict, qid: str, title: str, note: str = "") -> None:
    rows = m["branch"].get(qid) or []
    with theme.card(f"role-{qid}", border=True):
        st.subheader(title, anchor=False)
        if not rows:
            st.caption("이 문항 응답 없음(역할의 갈라지는 문항이 꺼져 있거나 해당자 없음)")
            return
        out = ""
        for r in sorted(rows, key=lambda x: -(x["p"] or 0)):
            if r["option"] in ("해당 없음",):
                continue
            out += U.rate_line(r["option"], r)
        U.html(out)
        st.caption((note + " · " if note else "") + f"해당자 {rows[0]['den']}명 기준 · 응답자 기준")


def _causes(m: dict) -> None:
    """원인별 응답 비율과 개선안 후보(C-추가2): 필름 살 때 망설이는 이유와 안 쓰게 된 이유를 원인 코드로, 개인 고객 액션 중 원인이 맞는 것."""
    from axagent.study import reference as R

    sc = m.get("sales_causes") or {}
    with theme.card("role-causes", border=True):
        st.subheader("원인별 응답 비율(원인 코드)", anchor=False)
        if not sc.get("causes"):
            st.caption("응답 없음")
            return
        U.html("".join(U.rate_line(f"{c['code']} {c['name']}", c) for c in sc["causes"]))
        st.caption(f"필름을 6개월에 한 번 이하로 사는 보유자의 망설이는 이유와 거의 안 쓰는 보유자의 이유 · {sc['den']}명 기준 · 보기와 원인 코드 1대1")
    with theme.card("role-actions", border=True):
        st.subheader("개선안 후보(액션 목록에서)", anchor=False)
        for c in sc["candidates"]:
            U.html(f"<div style='font-size:.84rem'><b>{theme.esc(c['action'])} {theme.esc(c['name'])}</b> · {theme.esc(c['code'])} {theme.esc(c['cause'])} "
                   f"{pct(c['rate']['p'])}({c['rate']['num']}/{c['rate']['den']}) · 단위 비용 {c['unit_cost']:,.0f}원"
                   + (f" · 1,000명당 기대 효과 {c['effect_per_1000']:,.0f}원 {U.tag('가정')}" if c.get("effect_per_1000") else "")
                   + f"<br><span style='color:#8A9099;font-size:.72rem'>근거 응답 {theme.esc(', '.join(c['ids'][:6]))} · 성과 지표 {theme.esc(c['kpi'])}</span></div>")
        st.caption(f"순위 · {sc.get('basis', '')}")


def _sales(m: dict) -> None:
    _causes(m)
    _rates(m, "N1", "구매 장벽(사지 않은 이유, 최대 둘)", "인스탁스 없는 사람")
    _rates(m, "N2", "조건별 반응(사 볼 조건, 최대 둘)", "설문 대체 지표")
    fun = m["funnel"]
    with theme.card("role-funnel", border=True):
        st.subheader("깔때기 전환(비노출)", anchor=False)
        aw, tr, ow = fun.get("aware", {}), fun.get("tried", {}), fun.get("own", {})
        conv1 = Rate(tr.get("num", 0), aw.get("num", 0)).as_dict() if aw.get("num") else {}
        conv2 = Rate(ow.get("num", 0), tr.get("num", 0)).as_dict() if tr.get("num") else {}
        U.html(U.rate_line("인지", aw) + U.rate_line("써 봄", tr) + U.rate_line("보유", ow)
                   + (U.rate_line("인지에서 써 봄으로", conv1) if conv1 else "") + (U.rate_line("써 봄에서 보유로", conv2) if conv2 else ""))
    _rates(m, "A0", "산 이유(최대 둘)", "가지고 있고 최근 사용")
    _rates(m, "A1", "필름 재구매 주기", "가지고 있고 최근 사용")


def _md(m: dict, s, sid: str) -> None:
    _rates(m, "P1", "원하는 구성", "연말 계획 있음")
    _rates(m, "P2", "선물 금액 구간", "연말 계획 있음")
    with theme.card("role-md-cross", border=True):
        st.subheader("구성별 선물 고려율(14번 4~5점)", anchor=False)
        resp = [r for r in s.responses(sid) if r["answers"].get("P1")]
        out = ""
        for opt in sorted({r["answers"]["P1"] for r in resp}):
            g = [r for r in resp if r["answers"]["P1"] == opt and r["answers"].get("Q14")]
            num = sum(1 for r in g if str(r["answers"]["Q14"]) in ("4", "5"))
            out += U.rate_line(opt, Rate(num, len(g)).as_dict())
        U.html(out or "응답 없음")
        st.caption("시험판매안 재료 · 구성 후보 × 금액 구간, 시험 매장과 기간과 판정 기준은 ⑤ 실행안(MD)에서. 초도 수량은 판매 자료 연결 시")


def render(role: str, s, sid: str, d: dict) -> None:
    m = d["m"]
    U.html(U.tags("응답자 기준") + f" {role} 화면 · 같은 응답, 다른 칸")
    if role == "영업":
        _sales(m)
    else:
        _md(m, s, sid)
    with theme.card("role-sales-only", border=True):
        st.subheader("판매 자료가 필요한 칸", anchor=False)
        sd = m.get("sales_data")
        if not sd:
            U.html(" ".join(U.tag(f"{x} · 판매 자료 연결 시", "없음") for x in SALES_ONLY))
            st.caption("① 조사 설정의 '판매 자료 연결(가상)'을 켜면 채워짐")
            return
        U.html(U.tags("가상") + f" 구매율(방문 대비 주문) {pct(sd['purchase_rate'], 2)} · 재구매율 {pct(sd['repeat_rate'])} · 객단가 "
               f"{sd['aov']:,.0f}원 · 품목별 판매 " + ", ".join(f"{k} {v['qty']:,.0f}개 {v['amount'] / 1e4:,.0f}만 원" for k, v in sd["by_item"].items()))
        st.caption("판매율, 재고 소진율, 초도 수량은 재고 자료가 있어야 함 · 출처 가상 판매 자료(시연용)")
