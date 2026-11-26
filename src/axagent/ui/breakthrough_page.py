"""돌파구 (11/22 밤 8부). 묶음(주요 원인, 11/22 16부에 원인 단위로 바꿈)마다 어디를 어떻게 챙길지: 상황 요약, 우리 처방, 시장 사례(같은 위기를 넘긴 회사, 19부에 자사·같은 업종·다른 업종 꼬리표),
회사 안 회복 사례, 현장 기록('우리가 실제로 한 일').

- 숫자는 사례 조사 산출물(cases)과 처방(prescriptions)에서. 이 화면은 그리기와 사람 입력(고친 추천, 현장 기록)만 한다.
- 링크는 검색 결과로 받은 주소만, 열어 본 결과가 '열림'인 것은 위에, '자동 확인 안 됨'은 따로. 열리지 않은 링크는 보이지 않는다.
- 회사 안 사례는 늘 '함께 나타난 변화이며 원인이라고 단정하지 않음'을 붙인다.
"""

from __future__ import annotations

import html
import time
from collections import Counter
from typing import Any

import pandas as pd
import streamlit as st

from axagent.cases import internal as ic
from axagent.cases import links as lk
from axagent.cases import market as mk
from axagent.cases.groups import NO_AMOUNT, NO_DECLINE, amount_text, amount_view
from axagent.decide.evidence import drop_evidence_ids
from axagent.cases.tool import case_id
from axagent.ui import data, nav, shell, theme


def pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:+.0f}%"


def won(v: float | None) -> str:
    from axagent.decide import impact as im

    return "셀 수 없음" if v is None else im.won(v)


def our_rx(store: Any, run_id: str, members: list[str]) -> list[tuple[str, int]]:
    """묶음 거래처에 낸 우리 처방(액션 이름, 거래처 수). 오케스트레이터 뒤에만 있다."""
    cnt: Counter = Counter()
    for p in store.get(run_id, "prescriptions") or []:
        if p.get("target") in members and p.get("action_name"):
            cnt[p["action_name"] + (" (보류)" if p.get("dropped") else "")] += 1     # 한도 초과 등으로 보류된 처방도 보임
    return cnt.most_common(3)


def edits(store: Any, run_id: str) -> dict:
    return store.get(run_id, "case_edits") or {}


def save_edit(store: Any, run_id: str, gid: str, original: str, text: str, by: str) -> None:
    """'우리 방식으로 고치기': 원래 추천과 고친 글을 둘 다 남긴다. 승인 ② 실행 계획에 들어간다(action_finalize)."""
    cur = edits(store, run_id)
    cur[gid] = {"original": original, "edited": text.strip(), "by": by, "at": time.strftime("%Y-%m-%d %H:%M")}
    store.put(run_id, "case_edits", cur, step="breakthrough")


def add_field_record(store: Any, run_id: str, *, unit_kind: str, unit: str, group_key: str, text: str, role: str) -> dict:
    """'우리가 실제로 한 일'. 결과(다음 회차 실제 또는 시간 앞당기기의 가상 결과)가 있으면 구분 표시와 함께 붙여 저장한다.
    다음 실행의 회사 안 사례에 '현장 기록' 출처로 나온다."""
    tf = store.get(run_id, "time_forward") or {}
    result = None
    if unit_kind == "거래처":
        for r in tf.get("prescription_results") or tf.get("results") or []:
            if r.get("target") == unit:
                result = {"kind": "가상 결과", "value": r.get("outcome") or r.get("result") or r.get("status")}
                break
    rec = {"unit_kind": unit_kind, "unit": unit, "group_key": group_key, "text": text.strip(), "role": role,
           "date": time.strftime("%Y-%m-%d"), "result": result}
    cur = store.get(run_id, "field_actions") or []
    store.put(run_id, "field_actions", cur + [rec], step="field_actions")
    return rec


def _link(url: str, label: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(label)}</a>'


def _esc(s: str) -> str:
    return html.escape(str(s or ""))


def market_block(store: Any, run_id: str, g: dict, m: dict | None, virtual: bool) -> None:
    theme.card_title("시장 사례", "같은 위기를 넘긴 회사")
    if virtual:
        st.info(mk.VIRTUAL)
        return
    if not m:
        st.caption("조사 대상이 아닌 묶음입니다. " + (g.get("why") or ""))
        return
    status = m.get("status")
    if status == mk.OFF:
        st.info(mk.OFF + ". 원인별 시장 사례는 다른 실행(시연에서는 실행 I)에서 봅니다.")
        return
    if status == mk.FAILED:
        st.warning("조사 실패: " + "; ".join(m.get("notes") or []))
        return
    if m.get("crisis_types"):
        st.caption("위기 유형: " + " · ".join(c["name"] for c in m["crisis_types"]))
    vis = mk.visible_sources(m)
    opened = [s for s in vis if s["state"] == lk.OPEN]
    line = m.get("line") or {}
    evidence = m.get("evidence") or []
    shown_line = status == mk.FOUND and not line.get("hidden")
    if shown_line:
        st.markdown(f"**{drop_evidence_ids(line['text'])}**")
        st.caption(f"근거 사례 {len(evidence) or len(line.get('source_ids') or [])}건({', '.join(line.get('kinds') or [])}) · "
                   f"확인된 출처 {len(opened)}건 · 검토 {((m.get('review') or {}).get('verdict') or '')}")
        ed = edits(store, run_id).get(g["gid"]) or {}
        with st.expander("우리 방식으로 고치기" + (" · 고침" if ed else "")):
            txt = st.text_area("고친 추천(승인 ② 실행 계획에 들어감)", value=ed.get("edited") or line["text"],
                               key=f"edit:{run_id}:{g['gid']}")
            if st.button("고친 글 저장", key=f"save:{run_id}:{g['gid']}"):
                save_edit(store, run_id, g["gid"], line["text"], txt, shell.role())
                st.session_state["flash"] = "고친 추천을 저장했습니다. 원래 추천도 함께 남습니다."
                st.rerun()
            if ed:
                st.caption(f"원래 추천: {ed['original']} · 고친 사람 {ed['by']} · {ed['at']}")
    else:                                          # 19부: 숨긴 이유는 쉬운 한 줄, 내부 표현은 펼친 곳(조사 기록)에만
        st.warning(mk.plain_reason(m))
    if evidence:                                   # 17부: 근거 줄(회사(업종, 연도) · 한 일 · 결과)과 줄마다 링크
        shown = {s["id"] for s in vis}
        items = []
        for e in evidence:
            who = e.get("tag") or mk.industry_tag(e.get("company", ""), e.get("industry", ""))
            tag = " · ".join([f"{e['kind']}({e['grade']}등급)"] + list(e.get("labels") or []))
            link = _link(e["url"], "출처") if e["source_id"] in shown else "출처 확인 안 됨"
            items.append(f"<li>{theme.pill(who)} {_esc(e['text'])} <span style='opacity:.7'>[{_esc(tag)}]</span> {link}</li>")
        body = "<ul style='margin:4px 0 0 18px;padding:0'>" + "".join(items) + "</ul>"
        if m.get("promo_only"):                    # 17부 후속: 업체 홍보 글만 있으면 접어서 참고로
            with st.expander(f"참고(업체 홍보 글) {len(evidence)}건"):
                theme.html(f"<div style='font-size:0.88rem;line-height:1.55'>{body}</div>")
        elif shown_line:
            theme.html(f"<div style='font-size:0.88rem;line-height:1.55'>근거 사례{body}</div>")
        else:                                      # 19부: 한 줄을 숨긴 원인은 근거 사례도 접어 둔다
            with st.expander(f"근거 사례 {len(evidence)}건과 조사 기록"):
                theme.html(f"<div style='font-size:0.88rem;line-height:1.55'>{body}</div>")
                if m.get("notes"):
                    st.caption("조사 기록: " + "; ".join(m["notes"]))
    elif not shown_line and m.get("notes"):
        with st.expander("조사 기록"):
            st.caption("; ".join(m["notes"]))
    elif m.get("cases"):                           # 8부 결과(근거 줄이 없던 때)
        shown = {s["id"] for s in vis}
        rows = [{"사례 ID": case_id(g["gid"], c["source_id"]), "회사": c["company"], "업종": c["industry"],
                 "한 일": c["action"], "결과": c["result"],
                 "날짜": (c.get("date") or "—") + (f" ({mk.OLD})" if c.get("old") else ""), "종류": c.get("source_kind"),
                 "관련도": c.get("relevance"), "확인": c.get("link_state")} for c in m["cases"] if c["source_id"] in shown]
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if vis:
        best: dict[str, dict] = {}
        for c in m.get("cases") or []:
            if c.get("relevance", 0) > (best.get(c["source_id"]) or {}).get("relevance", -1):
                best[c["source_id"]] = c
        with st.expander(f"출처 목록 {len(vis)}건(열림 {len(opened)}건)"):
            st.dataframe(pd.DataFrame([{
                "출처": s["id"], "제목": (s.get("page_title") or s.get("title") or s["url"])[:60],
                "등급": f"{s.get('grade', mk.grade_of(s.get('kind', '')))}등급", "종류": s.get("kind", ""),
                "날짜": str(s.get("year") or (best.get(s["id"]) or {}).get("year") or "—"),
                "관련도": (best.get(s["id"]) or {}).get("relevance", "—"),
                "관련도 근거 문장": ((best.get(s["id"]) or {}).get("relevance_quote") or "")[:80],
                "확인 상태": s["state"], "주소": s.get("final_url") or s["url"]} for s in vis]), hide_index=True,
                width="stretch", column_config={"주소": st.column_config.LinkColumn("주소", display_text="열기")})
    if m.get("dropped_cases"):
        st.caption(f"출처 글에서 확인되지 않아 버린 사례 {len(m['dropped_cases'])}건(회사 이름이나 한 일 문장이 출처 글에 없음)")
    if m.get("dropped_queries"):
        st.caption(f"거래처 정보가 섞여 버린 검색어 {len(m['dropped_queries'])}개")


def internal_block(i: dict | None, run_id: str) -> None:
    theme.card_title("회사 안 사례", "과거에 같은 유형으로 떨어졌다가 회복한 거래처")
    if not i:
        st.caption("조사 대상이 아닌 묶음입니다.")
        return
    st.caption(ic.CAVEAT)

    def details() -> None:                         # 19부: 단계별 숫자와 기준은 펼친 곳에만
        with st.expander("비교 기준과 단계별 숫자"):
            for k, s in enumerate(i.get("steps") or [], start=1):     # 16부: 같은 유형·원인 → 같은 원인 → 같은 유형
                st.caption(f"{k}단계 {s['basis']}: 비교 거래처 {s['n']}곳" + (" ← 이 기준을 씀" if k == i.get("step") else ""))
            st.caption(f"기준 {i.get('basis', '')} · 규모 {i.get('tercile', '')} · 하락 폭 {i.get('band', '')} · "
                       f"비교 거래처가 5곳 이상이어야 비교함")

    if i.get("status") == ic.FEW:
        n = int(i.get("comparable") or 0)
        st.warning("과거에 같은 처지에서 회복한 거래처 기록이 없음(비교 0곳)" if n == 0 else
                   f"과거에 같은 처지였던 거래처가 {n}곳뿐이라 비교하지 않음(5곳 미만)")
        details()
        return
    if i.get("status") not in ("있음", "뚜렷한 차이 없음"):
        st.warning(f"{i.get('status')}: " + "; ".join(i.get("notes") or []))
        return
    line = i.get("line") or {}
    if line.get("text"):
        st.markdown(f"**{line['text']}**")
    elif line.get("blocked"):
        st.caption("한 줄은 숫자 검사에서 막혀 보이지 않습니다(" + line.get("why", "") + ")")
    st.caption(f"비교 거래처 {i['comparable']}곳({i['basis']}, 규모 {i['tercile']}, 하락 폭 {i['band']}) · "
               f"회복 {len(i.get('recovered') or [])}곳, 회복 못 함 {len(i.get('not_recovered') or [])}곳")
    if i.get("facts"):
        st.dataframe(pd.DataFrame([{"함께 나타난 변화": f["change"], "회복한 곳": f"{f['recovered'][1]}곳 중 {f['recovered'][0]}곳",
                                    "회복 못 한 곳": f"{f['not_recovered'][1]}곳 중 {f['not_recovered'][0]}곳",
                                    "출처": f.get("source", "")} for f in i["facts"]]),
                     hide_index=True, width="stretch")
    details()
    rec = i.get("recovered") or []
    if rec and "customer" in nav.PAGES:
        cols = st.columns(min(4, len(rec)))
        for k, code in enumerate(rec[:8]):
            cols[k % len(cols)].page_link(nav.PAGES["customer"], label=f"회복 {code}", query_params={"run": run_id, "code": code})


def knowhow_block(store: Any, run_id: str, g: dict) -> None:
    """36부: 같은 원인을 겪고 처방 없이 스스로 회복한 고객이 바꾼 것. 거래처 이름, 상호, 코드는 보이지 않는다."""
    from axagent.cases import knowhow as khm
    from axagent.refdata import load_refdata

    ref = load_refdata(store.get_run(run_id)["config"].get("assets_dir"))
    if not khm.is_on(ref.th):
        return
    st.markdown("---")
    theme.card_title("고객 노하우", "같은 원인을 겪고 처방 없이 스스로 회복한 고객이 바꾼 것(설문 답)")
    cause = g.get("cause")
    evs = [e for e in khm.by_cause(khm.cases_for(store, run_id), ref.th).get(cause or "", [])
           if not g.get("types") or e["group"] in (g.get("types") or {}) or e["group_kind"] == "업종"]
    if not evs:
        st.caption(f"같은 원인을 겪고 스스로 회복한 고객의 답이 없거나 {int(khm.th_num(ref.th, khm.SHOW_MIN))}곳보다 적어 보이지 않음")
        return
    for e in evs:
        st.markdown(f"**{khm.line(e)}**")
        st.caption(f"{e['group_kind']} {e['group']} · 원인 {e['cause']} · 회복 방법은 고객이 고른 것과 가장 효과가 컸다고 적은 것. "
                   "함께 나타난 변화이며 원인이라고 단정하지 않음")


def field_block(store: Any, run_id: str, g: dict) -> None:
    theme.card_title("현장 기록", "우리가 실제로 한 일 · 다음 실행의 회사 안 사례에 '현장 기록'으로 나옴")
    recs = [r for r in store.get(run_id, "field_actions") or [] if r.get("group_key") == g["key"] or r.get("unit") in g["members"]]
    for r in recs:
        res = r.get("result") or {}
        st.caption(f"{r['date']} · {r['role']} · {r['unit_kind']} {r['unit']}: {r['text']}"
                   + (f" · 결과({res.get('kind')}): {res.get('value')}" if res else ""))
    with st.form(key=f"field:{run_id}:{g['gid']}", clear_on_submit=True):
        c = st.columns([2, 3])
        unit = c[0].selectbox("단위", ["묶음"] + g["members"], key=f"fu:{run_id}:{g['gid']}")
        text = c[1].text_input("한 일(짧게)", key=f"ft:{run_id}:{g['gid']}")
        if st.form_submit_button("기록 저장") and text.strip():
            add_field_record(store, run_id, unit_kind="묶음" if unit == "묶음" else "거래처",
                             unit=g["gid"] if unit == "묶음" else unit, group_key=g["key"], text=text, role=shell.role())
            st.session_state["flash"] = "현장 기록을 저장했습니다."
            st.rerun()


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "돌파구", "어디를 어떻게", screen="breakthrough")
    if not run_id:
        st.info("아직 실행이 없습니다.")
        return
    if (msg := st.session_state.pop("flash", None)):
        st.success(msg)
    cases = store.get(run_id, "breakthrough")
    if not cases:
        st.info("이 실행에는 사례 조사 결과가 없습니다(사례 조사 단계 전에 만든 실행이거나 분석 단계 전). "
                f"`axagent cases {run_id}`로 만들 수 있습니다.")
        return
    if cases.get("status") == "사례 조사 실패":
        st.error(f"사례 조사 실패: {cases.get('error', '')}. 파이프라인은 멈추지 않고 이어졌습니다.")
        return
    gs = [g for g in cases.get("groups") or [] if g.get("investigate")]
    if not cases.get("declining"):                 # 16부: 하락 거래처가 없는 실행
        st.info(f"{NO_DECLINE}. 매출 지표가 하락 기준(-{cases.get('drop', 0.1) * 100:.0f}%) 이상 떨어진 거래처가 생기면 원인별로 "
                "다른 회사의 회복 사례와 회사 안 회복 사례를 찾습니다.")
        return
    if not gs:
        st.info(f"조사할 묶음이 없습니다. 매출이 떨어진 거래처 {cases.get('declining', 0)}곳, 묶음 {len(cases.get('groups') or [])}개"
                f"(묶음 하락 기준 -{cases.get('group_drop', 0) * 100:.0f}%, 최소 {cases.get('min_size', 3)}곳).")
        if cases.get("groups"):
            st.dataframe(pd.DataFrame([{"묶음": g["key"], "거래처": g["n"], "매출 변화율": pct(g["sales_change"]),
                                        "이유": g["why"]} for g in cases["groups"]]), hide_index=True)
        return
    want = st.query_params.get("group")
    keys = [g["gid"] for g in gs]
    idx = keys.index(want) if want in keys else 0
    pick = st.selectbox("묶음", keys, index=idx, format_func=lambda k: next(g["key"] for g in gs if g["gid"] == k),
                        key=f"bt-group:{run_id}")
    g = next(x for x in gs if x["gid"] == pick)
    with theme.card("bt-situation"):
        types = g.get("types") or {}
        theme.card_title(g["key"], f"{g['unit']} 단위 묶음 · {g['months']}"
                         + (" · " + ", ".join(f"{k} {v}곳" for k, v in types.items()) if types else ""))
        av = amount_view(lambda k: store.get(run_id, k), g)     # 19부: 금액이 없는 거래처는 0원 대신 출력 매수 차이
        help_opp = "그 앞 3개월 월평균 매출 - 최근 3개월 월평균(줄어든 곳만 더함)"
        tiles = [("위험 거래처", f"{g['n']}곳", None, None)]                 # 34부: 값이 없는 칸(—)은 숨김
        if g.get("sales_change") is not None:
            tiles.append(("매출 변화율", pct(g["sales_change"]), None, None))
        if g.get("freq_change") is not None:
            tiles.append(("주문 빈도 변화", pct(g["freq_change"]), None, None))
        if av["all_no_amount"]:                  # 34부: 출력 매수로 재는 묶음은 출력 변화를 큰 숫자로
            detail = (f" 출력 월평균: 그 앞 3개월 {av['prints_prev']:,.0f}매 → 최근 3개월 {av['prints_last']:,.0f}매."
                      if av["prints_gap"] is not None else "")
            big = f"{av['prints_gap']:+,.0f}매/월" if av["prints_gap"] is not None else "금액 없음"
            tiles.append(("출력 변화(월)" if av["prints_gap"] is not None else "남은 기회 금액(월)", big,
                          help_opp + ". 주문 금액이 없고 기기 출력 매수만 있는 거래처라 금액으로 세지 않음." + detail,
                          "금액 없음 · 출력 매수 기준(최근 3개월 월평균, 그 앞 3개월 대비)"))
        else:
            tiles.append(("남은 기회 금액(월)", won(g["opportunity"]), help_opp,
                          f"금액 없는 거래처 {len(av['no_amount'])}곳은 빠짐 · {amount_text(av, short=True)}" if av["no_amount"] else None))
        c = st.columns(len(tiles))
        for col, (label, value, hp, cap) in zip(c, tiles):
            col.metric(label, value, help=hp)
            if cap:
                col.caption(cap)
        if g.get("breakdown"):                     # 16부: 원인 묶음 안 세부 표
            with st.expander("세부 표(고객 유형별·지역별 거래처 수와 매출 변화율)"):
                st.dataframe(pd.DataFrame([{**b, "매출 변화율": pct(b["매출 변화율"])} for b in g["breakdown"]]),
                             hide_index=True, width="stretch")
        rx = our_rx(store, run_id, g["members"])
        st.caption("우리 처방: " + (", ".join(f"{a} {n}곳" for a, n in rx) if rx else "아직 없음(오케스트레이터와 처방 조합 뒤에 생김)"))
        if "customer" in nav.PAGES:                     # 10부: 거래처마다 방문 브리핑으로
            cols = st.columns(min(6, len(g["members"])))
            for k, code in enumerate(g["members"][:6]):
                cols[k % len(cols)].page_link(nav.PAGES["customer"], label=f"방문 브리핑 {code}",
                                              query_params={"run": run_id, "code": code, "brief": "1"})
    left, right = st.columns(2, gap="small")
    with left, theme.card("bt-market", height="stretch"):
        market_block(store, run_id, g, (cases.get("market") or {}).get(g["gid"]), bool(cases.get("virtual")))
        m_case = (cases.get("market") or {}).get(g["gid"])
        if m_case and (m_case.get("queries") or m_case.get("sources")):
            from axagent.ui import agent_trace

            with st.expander("에이전트 조사 기록(검색어, 찾은 출처와 등급, 채택하고 버린 이유)"):
                agent_trace.market_trace(m_case)
    with right, theme.card("bt-internal", height="stretch"):
        internal_block((cases.get("internal") or {}).get(g["gid"]), run_id)
        knowhow_block(store, run_id, g)             # 36부: 고객 노하우 스위치가 켜졌을 때만
    with theme.card("bt-field"):
        field_block(store, run_id, g)
    from axagent.ui import plan_ui

    plan_ui.plan_card(store, run_id)                # 31부: 기획안 올리기와 기획 연결 결과
    others = [x for x in cases.get("groups") or [] if not x.get("investigate")]
    if others:
        with st.expander(f"조사하지 않은 묶음 {len(others)}개"):
            st.dataframe(pd.DataFrame([{"묶음": x["key"], "단위": x["unit"], "거래처": x["n"],
                                        "매출 변화율": pct(x["sales_change"]), "이유": x["why"]} for x in others]),
                         hide_index=True, width="stretch")
