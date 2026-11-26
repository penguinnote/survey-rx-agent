"""홈 (첫 화면, 11/21). 이번 회차를 한 화면에(1440×820에서 스크롤 없이).

- 머리 줄: '홈 / 이번 회차', 실행과 역할 선택, 오른쪽 아래 숫자 셋(전망 기간 지키는 매출, 남은 기회 금액, 처방 실행률)과
  승인 대기(승인함으로).
- 1줄: 반원 게이지(4칸), 월 매출 흐름(8칸). 둘 다 사업 효과로. 게이지는 실행 전에는 처방 승인율(승인된 처방 수 ÷
  처방 제안 수, 청록 한 색), 실행 뒤(실적이 들어오면)에는 목표 달성률.
- 2줄: 고객 유형별 카드(실행 전 남은 기회 금액 막대, 실행 뒤 목표 달성률 목록. 기대와 실제로), 원인과 처방 상태 도넛,
  고객의 말(회차 진행판으로). 원인 도넛은 사업 효과 '원인별' 남은 기회 금액과 같은 기준.
- 승인 대기는 메뉴의 숫자(모든 실행)와 기준을 함께 적는다: '이 실행 n건 · 전체 m건'.
숫자는 모두 data.home()(사업 효과 계산과 실행 산출물)에서. 그래프 카드는 home_cards의 순수 함수가 만든 HTML을
theme.html()로 넣는다. 화면 이동은 st.page_link로만(HTML 안 링크는 새로고침되며 선택이 사라짐).
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from axagent.ui import data, home_cards, shell, theme


def _waiting(store: Any, run_id: str | None = None) -> int:
    """지금 역할 몫의 승인 대기 건수. run_id를 주면 그 실행만(메뉴 숫자는 모든 실행)."""
    r = shell.role()
    return sum(1 for a in store.pending_approvals()
               if (r == shell.ALL_ROLES or not a.get("approver") or a["approver"] == r)
               and (run_id is None or a.get("run_id") == run_id))


def _strip(h: dict | None, store: Any) -> None:
    from axagent.decide import impact as im

    items = []
    if h:
        k = h["kpi"]
        p = k["plan"]["지키는 매출"] or {}
        items.append({"label": f"앞으로 {h['months']}개월 지키는 매출 · 가정", "value": im.won(p.get("mid")),
                      "hover": f"범위 {im.won(p.get('lo'))}~{im.won(p.get('hi'))}. 처방 실행 시 기대 − 조치하지 않으면"})
        o = k["plan"]["남은 기회 금액"]
        items.append({"label": "남은 기회 금액 (월)", "value": im.won(o["value"]), "hover": f"처방 {o['n']}건"})
        r = k["result"]
        if r["집계"] and r.get("처방 실행률", {}).get("value") is not None:
            e = r["처방 실행률"]
            items.append({"label": "처방 실행률" + (" · 가상" if h["virtual"] else ""), "value": f"{e['value'] * 100:.0f}%",
                          "hover": f"승인 {e['of']}건 중 {e['n']}건"})
        else:
            items.append({"label": "처방 실행률", "value": home_cards.EMPTY, "muted": True,
                          "hover": f"{r['why']}입니다" if r.get("why") else ""})
    if items:
        theme.html(home_cards.kpi_strip(items))


def _approvals(store: Any, run_id: str | None) -> None:
    """제목 아래 승인 대기. 메뉴의 '승인함 N'은 모든 실행 기준이라 기준을 함께 적는다."""
    from axagent.ui import nav

    text = f"승인 대기 · 이 실행 {_waiting(store, run_id)}건 · 전체 {_waiting(store)}건"
    ch = store.get(run_id, "changes") if run_id else None
    row = st.container(horizontal=True, gap="medium") if ch else st
    if "inbox" in nav.PAGES:
        row.page_link(nav.PAGES["inbox"], label=text, help="메뉴의 승인함 숫자는 모든 실행 기준입니다")
    else:
        row.caption(text)
    if ch and "changes" in nav.PAGES:            # 9부: 기준 실행이 있을 때만 '지난번과 달라진 점' 한 줄(같은 줄에, 스크롤 없게)
        from axagent.track.changes import one_line

        row.page_link(nav.PAGES["changes"], label=f"지난번과 달라진 점 · {one_line(ch)}", query_params={"run": run_id})


def no_decline_line(cases: dict) -> None:
    """16부: 사례 조사를 했는데 하락 거래처가 없으면 카드 아래에 한 줄('어디를 어떻게' 자리)."""
    from axagent.cases.groups import NO_DECLINE

    if cases and "groups" in cases and not cases.get("declining") and cases.get("status") != "사례 조사 실패":
        theme.html(home_cards.muted_line(f"어디를 어떻게: {NO_DECLINE}"))


def where_how_rows(store: Any, run_id: str, cases: dict) -> list[dict]:
    """홈 '어디를 어떻게' 줄(8부). 조사 묶음 중 남은 기회가 큰 3개."""
    from axagent.cases import market as mk
    from axagent.cases.groups import amount_text, amount_view
    from axagent.ui.breakthrough_page import edits, our_rx

    gs = [g for g in cases.get("groups") or [] if g.get("investigate")]
    out = []
    ed = edits(store, run_id) if gs else {}
    for g in gs[:3]:
        m = (cases.get("market") or {}).get(g["gid"]) or {}
        i = (cases.get("internal") or {}).get(g["gid"]) or {}
        rx = our_rx(store, run_id, g["members"])
        if cases.get("virtual"):
            market, n = "가상 모드라 조사 안 함", 0
        elif m.get("status") == mk.FOUND and not (m.get("line") or {}).get("hidden"):
            market = (ed.get(g["gid"]) or {}).get("edited") or m["line"]["text"]
            n = sum(1 for s in mk.visible_sources(m) if s["state"] == "열림")
        else:
            market, n = m.get("status") or "조사 안 함", 0
        av = amount_view(lambda k: store.get(run_id, k), g)        # 19부: 금액이 없는 거래처는 0원 대신 출력 매수 차이
        out.append({"name": g["key"], "n": g["n"], "opp": g.get("opportunity"),
                    "opp_text": amount_text(av) if av["all_no_amount"] else "",
                    "rx": ", ".join(a for a, _ in rx[:2]), "market": market, "market_n": n,
                    "internal": ((i.get("line") or {}).get("text") or i.get("status") or "")})
    return out


def render() -> None:
    store = data.open_store()
    run_id = shell.current_run(store)
    h = None
    if run_id and store.get(run_id, "data_profiles"):
        h = data.home(store, run_id)
    shell.header(store, "홈", "이번 회차", below_right=lambda rid: _strip(h, store), screen="home",
                 below_left=lambda rid: _approvals(store, rid))
    if not run_id:
        st.info("아직 실행이 없습니다. 회차 진행판에서 파일을 올려 새 실행을 시작하세요.")
        return
    if h is None:
        st.info("데이터 판정까지 간 실행이 아니라 홈 숫자를 셀 수 없습니다. 회차 진행판에서 진행 상황을 보세요.")
        return
    q = {"run": run_id}
    k = h["kpi"]
    r = k["result"]
    why = (f"{r['why']}입니다" if r.get("why") else "실적이 들어오면 집계")
    top = st.columns([4, 8], gap="small")
    scope = h["scope"]                         # 게이지, 유형별, 월 매출 흐름 모두 같은 기준(보통 처방 대상)
    with top[0], theme.card("goal", height="stretch"):
        g = h["goal"]
        if g:
            theme.card_title("목표 달성률", f"{g['month']} · {scope}" + (" · 가상" if g.get("virtual") else ""),
                             link=("impact", "사업 효과"), query=q)
            base = g.get("baseline")
            theme.html(home_cards.gauge(g["value"], **h["gauge"],
                                        vs_base=(g["actual"] / base - 1) if base else None,
                                        to_goal=g["target"] - g["actual"], uid="home-gauge",
                                        actual="실제(가상)" if g.get("virtual") else "실제"))
        else:                                   # 31부: 실행 전에는 처방 승인율 대신 '이번 주 에이전트가 한 일'
            from axagent.track.update import week_summary
            from axagent.ui import news_ui

            a = h["approval"]
            theme.card_title("이번 주 에이전트가 한 일", f"처방 제안 {a['proposed']}건 중 승인 {a['approved']}건",
                             link=("today", "오늘 할 일"), query=q)
            theme.html(news_ui.week_card_html(week_summary(store, run_id)) + news_ui.recent_html(store, run_id))
    with top[1], theme.card("flow", height="stretch"):
        theme.card_title("월 매출 흐름", f"만 원 · {h['scope']} · 기대와 범위는 가정", link=("impact", "사업 효과"), query=q)
        theme.html(home_cards.flow(h["flow"], h["today"], uid="home-flow"))
    bottom = st.columns([4, 4, 4], gap="small")
    cases = store.get(run_id, "breakthrough") or {}
    wh = where_how_rows(store, run_id, cases)
    with bottom[0], theme.card("types", height="stretch"):
        g = h["goal"]
        if wh:                                  # 8부: 사례 조사가 있으면 유형별 카드 자리에 '어디를 어떻게'
            theme.card_title("어디를 어떻게", "상위 묶음", link=("breakthrough", "돌파구"), query=q,
                             note="묶음 = 주요 원인 · 시장 사례는 확인된 출처 수" +
                                  (" · 가상 모드라 시장 사례 조사 안 함" if cases.get("virtual") else ""))
            theme.html(home_cards.where_how(wh, virtual=bool(cases.get("virtual"))))
        elif r["집계"]:
            theme.card_title("유형별 목표 달성", scope + (" · 가상" if g and g.get("virtual") else ""),
                             link=("results", "기대와 실제"), query=q)
            items = [{**t, "why": t["why"] or why} for t in h["types"]]
            theme.html(home_cards.type_goals(items, empty=why))
            no_decline_line(cases)
        else:                                   # 실행 전: 네 줄이 모두 '실행 뒤에 집계'인 화면을 만들지 않는다
            theme.card_title("유형별 남은 기회 (월)", scope, link=("impact", "사업 효과"), query=q,
                             note="고객 유형별 남은 기회 금액 · 가정 · 사업 효과와 같은 기준")
            theme.html(home_cards.type_opps(h["type_opps"]))
            no_decline_line(cases)
    with bottom[1], theme.card("donuts", height="stretch"):
        theme.card_title("원인과 처방 상태", link=("progress", "회차 진행판"), query=q,
                         note="원인: 남은 기회 금액 비중(사업 효과 '원인별'과 같은 기준) · 상태: 처방 건수")
        theme.html(home_cards.cause_donut(h["causes"], uid="home-cause"))
        theme.html(home_cards.status_donut(h["status"], data.STATUS_ORDER, data.STATUS_EXTRA, uid="home-status"))
    with bottom[2], theme.card("voices", height="stretch"):
        theme.card_title("고객의 말", "인용 확인을 통과한 문장", link=("progress", "회차 진행판"), query=q)
        theme.html(home_cards.voices(h["voices"]))
