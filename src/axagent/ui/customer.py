"""고객 상세 (U2). 거래처 하나의 회차별 설문 응답, 매출 추이, 사각지대 신호, 결정과 이유, 처방, 인터뷰 기록을 한 화면에.

- 응답 원문은 가린 뒤 보이고(이름, 전화번호, 주소), 표시 규칙대로 상호만 되돌린다. 대표자 개인정보는 계속 가린다.
- 주소에는 거래처 코드 대신 실행 안의 순번을 쓴다(?run=<실행>&n=<순번>).
- 평가 회차 응답은 보이되 '평가 회차(결정에 쓰지 않음)'로 표시한다.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axagent.decide.evidence import drop_evidence_ids
from axagent.ui import data, shell, theme

from axagent.refdata import ACCOUNT_TYPES  # noqa: E402  (고객 유형 설정 파일)


def risk_section(store, run_id: str, b: dict | None) -> None:
    """새 위험 점수(11/21 6부)와 후보 고르기(11/21 가): 어느 점수로 순위를 매겼는지와 왜, 신호별 가중치, 이 거래처의 기여도."""
    from axagent.analysis import backtest as bt

    info = store.get(run_id, "risk_model") or {}
    if not info:
        return
    st.markdown(f"**후보 순위에 쓴 점수: {info.get('kind', '')}**")
    st.caption(info.get("reason") or "")
    rk = (b or {}).get("risk")
    if rk and rk.get("rank_by") in (bt.TREND, bt.TREND_ADJ, bt.RANKAVG) and rk.get("parts"):
        from axagent.decide.orchestrator import _trend_part

        pt = rk["parts"]
        st.caption(f"이 거래처: 순위 점수 {rk.get('rank_score', 0):.2f}(0~1, 클수록 위험) · 규칙 점수 {pt['규칙 점수']:.2f} · "
                   + _trend_part(pt))
    if rk and rk.get("prob") is not None:
        st.metric("새 위험 점수" + (" (순위에 씀)" if rk.get("used_for_rank") and rk.get("rank_by", bt.NEW) == bt.NEW
                                 else " (참고)"), f"{rk['prob'] * 100:.0f}%",
                  help="학습 기간 안에서 다시 나눠 맞춘 로지스틱 회귀의 하락 확률")
        st.dataframe(pd.DataFrame([{"신호": k, "기여도": v, "방향": "위험을 올림" if v > 0 else "위험을 내림"}
                                   for k, v in (rk.get("contrib") or {}).items()]), hide_index=True,
                     width="stretch")
    sel = info.get("selection")
    if sel and sel.get("ok"):
        with st.expander("후보를 고른 근거 (학습 기간 안 확인 구간 AUC)"):
            st.dataframe(pd.DataFrame(bt.selection_rows(sel)), hide_index=True, width="stretch")
    w = ((info.get("model") or {}).get("weights")) or {}
    if w:
        with st.expander("신호별 가중치 (표준화한 신호 기준, 양수면 위험을 올림)"):
            st.dataframe(pd.DataFrame([{"신호": k, "가중치": round(v, 3)} for k, v in
                                       sorted(w.items(), key=lambda kv: -abs(kv[1]))]), hide_index=True)


def accounts(store, run_id: str) -> list[tuple[str, str]]:
    """(코드, 유형) 목록. 고객 정보, 사각지대 표, 결정에서 거래처만 모아 코드 순."""
    out: dict[str, str] = {}
    for c in store.get(run_id, "table:customers") or []:
        if c.get("customer_type") in ACCOUNT_TYPES:
            out[str(c["customer_code"])] = c["customer_type"]
    for b in store.get(run_id, "blindspots") or []:
        out.setdefault(b["code"], b.get("customer_type") or "")
    for d in store.get(run_id, "orchestrator_decisions") or []:
        if d.get("kind") == "거래처":
            out.setdefault(d["target"], d.get("customer_type") or "")
    return sorted(out.items())


def url(run_id: str, n: int) -> str:
    return f"/customer?run={run_id}&n={n}"


def index_of(store, run_id: str) -> dict[str, int]:
    return {c: i for i, (c, _) in enumerate(accounts(store, run_id))}


def _masker(store, run_id: str):
    from axagent.boundary.masker import Masker, Vocabulary

    return Masker(Vocabulary.from_json(store.get(run_id, "vocabulary")))


def _line(df, name: str):
    import altair as alt

    return alt.Chart(df).mark_line(point=True).encode(
        x=alt.X("월:O", title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True)),
        y=alt.Y(f"{name}:Q", title=None), tooltip=["월:O", f"{name}:Q"]).properties(height=200)


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "고객 상세", screen="customer")
    if not run_id or not store.get(run_id, "table:customers"):
        st.info("표준 테이블까지 간 실행이 없습니다." if not run_id else
                "이 실행은 아직 표준 테이블까지 가지 않았습니다. 위에서 다른 실행을 고르세요.")
        return
    qp = st.query_params
    accts = accounts(store, run_id)
    if not accts:
        st.info("이 실행에는 거래처가 없습니다.")
        return
    rv = data.revealer(store, run_id)
    n0 = int(qp["n"]) if str(qp.get("n", "")).isdigit() and int(qp["n"]) < len(accts) else 0
    n0 = next((i for i, a in enumerate(accts) if a[0] == qp.get("code")), n0)     # 사업 효과의 처방 카드 링크
    code, ctype = st.selectbox("거래처", accts, index=n0, format_func=lambda a: f"{rv.customer(a[0], a[1])} · {a[1]}",
                               key="cust_pick")
    show(store, run_id, code, ctype, rv)


def show(store, run_id: str, code: str, ctype: str, rv) -> None:
    from axagent.decide import interview as iv

    masker = _masker(store, run_id)

    def clean(t) -> str:
        return rv.text(masker.mask_text(str(t))) if t not in (None, "") else ""

    cust = next((c for c in store.get(run_id, "table:customers") or [] if str(c.get("customer_code")) == code), {})
    b = next((x for x in store.get(run_id, "blindspots") or [] if x["code"] == code), None)
    dec = next((d for d in store.get(run_id, "orchestrator_decisions") or [] if d["target"] == code), None)
    st.subheader(rv.customer(code, ctype))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("유형", ctype or "모름")
    c2.metric("지역", cust.get("region") or "모름")
    c3.metric(data.SIGNAL, data.stage_name(b["stage"]) if b else "후보 아님")
    mc = b.get("metric_change") if b else None
    c4.metric("매출 지표 변화", f"{mc * 100:+.0f}%" if mc is not None else "자료 없음")
    if mc is not None:                              # 34부: 아래 업종 차트의 변화율(최근 3개월, 작년 대비)과 기간·기준이 다름
        c4.caption(f"최근 달 · {b.get('metric_basis') or '계절 보정한 기대 수준 대비'}")
    if dec:
        st.info(f"오케스트레이터 결정: **{dec.get('action') or dec.get('status')}** · "
                    f"{clean(drop_evidence_ids(dec.get('reason') or ''))}")
    breakthrough_link(store, run_id, code)
    brief_section(store, run_id, code, ctype, rv)
    sector_chart(store, run_id, code)               # 24부: 섹터를 켠 실행만(자기 매출과 자기 업종 지수)
    names = ["설문 응답", "매출 추이", "신호", "결정과 처방", "인터뷰", "에이전트 기록"]
    if st.query_params.get("tab") == "agent":       # 32부: 홈 '최근 판단'에서 누르면 에이전트 기록이 먼저 열림
        names = [names[-1]] + names[:-1]
    made = dict(zip(names, st.tabs(names)))
    tabs = [made[n] for n in ("설문 응답", "매출 추이", "신호", "결정과 처방", "인터뷰", "에이전트 기록")]
    with tabs[5]:                                   # 31부: 오케스트레이터와 갱신 에이전트가 이 거래처를 본 기록
        from axagent.ui import agent_trace, news_ui

        agent_trace.customer_tab(store, run_id, code)
        news_ui.news_form(store, run_id, code=code, key=f"cust_news:{code}")

    split = store.get(run_id, "period_split") or {}
    eval_rounds = {str(r) for r in split.get("eval_rounds") or []}
    with tabs[0]:
        rows = [r for r in store.get(run_id, "table:responses") or [] if str(r.get("customer_code")) == code]
        if not rows:
            st.caption("응답이 없습니다.")
        else:
            rounds = sorted({str(r["round"]) for r in rows})
            table: dict[str, dict[str, str]] = {}
            for r in rows:
                col = f"{r['round']}회차" + (" (평가 회차, 결정에 쓰지 않음)" if str(r["round"]) in eval_rounds else "")
                table.setdefault(r["question_id"], {})[col] = clean(r.get("answer"))
            st.dataframe(pd.DataFrame(table).T, width="stretch")
            missing = [x for x in (store.get(run_id, "summary_list") or {}).get("rounds") or [] if x not in rounds]
            if missing:
                st.warning(f"응답이 없는 회차: {', '.join(missing)}")

    with tabs[1]:
        series = {}
        for name, key, date_f, val_f in (("주문 수량", "orders", "order_date", ("quantity",)),
                                          ("출력 매수", "devices", "period", ("prints",))):
            rows = [r for r in (store.get(run_id, f"table:{key}") or []) if str(r.get("customer_code")) == code]
            if rows:
                from axagent.decide.evaluate import monthly

                series[name] = monthly(rows, date_f, val_f).get(code, {})
        if not series:
            st.caption("매출 지표 자료가 없습니다.")
        for name, m in series.items():
            df = pd.DataFrame({"월": list(m), name: list(m.values())}).set_index("월").sort_index()
            st.markdown(f"**{name}** (월별)")
            theme.chart(_line(df.reset_index(), name))
            if split.get("eval_start"):
                st.caption(f"{split['eval_start'][:7]}부터는 평가 기간(결정에 쓰지 않음)")
        if b and b.get("metric_basis"):
            st.caption(f"매출 지표 변화 근거: {b['metric_basis']}")

    with tabs[2]:
        if not b:
            st.caption("사각지대 점수를 매기지 않은 거래처입니다.")
        else:
            st.markdown(f"점수 {b['score']:.2f} · 같은 유형 상위 {b['top_share'] * 100:.0f}%"
                        if b.get("top_share") is not None else f"점수 {b['score']:.2f}")
            st.dataframe(pd.DataFrame([{"신호": k, "값": round(v, 2)} for k, v in (b.get("signals") or {}).items()]),
                         hide_index=True)
            for r in b.get("reasons") or []:
                st.caption(f"- {clean(r)}")
            if b.get("unavailable_signals"):
                st.caption("쓸 수 없는 신호: " + ", ".join(b["unavailable_signals"]))
        risk_section(store, run_id, b)

    with tabs[3]:
        if dec:
            st.markdown(f"**결정** {dec.get('action') or dec.get('status')} · 제안 {dec.get('proposed_by', '')} · "
                        f"출처 {', '.join(dec.get('sources') or []) or '없음'}")
            for ch in dec.get("changes") or []:
                st.caption(f"코드가 바꾼 이유: {clean(ch)}")
            if dec.get("evidence"):
                st.dataframe(pd.DataFrame([{"근거 ID": e.get("id"), "출처": e.get("source"), "원문(가린 글)": clean(e.get("text"))}
                                           for e in dec["evidence"]]), hide_index=True, width="stretch")
            if dec.get("tools"):
                st.caption("조사에 쓴 도구: " + ", ".join(dec["tools"]))
            st.markdown(f"[근거와 도구 따라가기](/evidence?run={run_id}&k=결정:{code})")
        rx = [p for p in store.get(run_id, "action_rx") or store.get(run_id, "prescriptions") or [] if p["target"] == code]
        from axagent.track import loop

        rst = loop.rx_status(store, run_id)          # 33부: 처방별 출처와 실행 여부(승인된 것만, 실행 기록이 있으면 실행함)

        def ran(key: str, status: str = "선택") -> str:
            x = rst.get(key)
            if not x:
                return "승인 전" if status == "선택" else "—"
            rec = x.get("record") or {}
            return x["executed"] + (f" ({rec.get('date')}, {rec.get('by') or rec.get('role')})" if rec else "")
        if rx:
            st.markdown("**처방**")
            st.dataframe(pd.DataFrame([{
                "액션": f"{p['action_id']} {p.get('action_name', '')}", "상태": p["status"], "출처": "회차",
                "실행": ran(loop.rx_key(run_id, code, p["action_id"]), p["status"]),
                "기대 효과(월, 원)": (f"{p['numbers']['effect_lo']:,.0f}~{p['numbers']['effect_hi']:,.0f}"
                                  if p["numbers"].get("effect_lo") is not None else "세지 못함"),
                "비용(원)": f"{p['numbers']['cost']:,.0f}", "기한": p["numbers"].get("due", ""),
                "메모": " / ".join(clean(n) for n in p.get("notes") or [])} for p in rx]), hide_index=True,
                width="stretch")
        ups = [x for x in rst.values() if x["source"] == loop.UPDATE_SRC and x["target"] == code]
        if ups:
            st.markdown("**갱신에서 승인한 처방**")
            st.dataframe(pd.DataFrame([{
                "액션": x["action"], "출처": "갱신", "실행": ran(x["key"]), "기한": x["due"],
                "기대 효과(월, 원)": (f"{x['numbers']['effect_lo']:,.0f}~{x['numbers']['effect_hi']:,.0f}"
                                  if (x["numbers"] or {}).get("effect_lo") is not None else "세지 못함"),
                "성공 가능성": f"{(x['numbers'] or {}).get('success_p', 0.5) * 100:.0f}%"} for x in ups]),
                hide_index=True, width="stretch")
        card = next((c for c in store.get(run_id, "rx_cards") or [] if c["target"] == code), None)
        if card:
            with st.expander("처방 카드", expanded=st.query_params.get("card") == "1" and st.query_params.get("code") == code):
                st.text(rv.text(card["text"]))
        dec2 = store.get(run_id, "action_decisions") or {}
        units = [u for u in store.get(run_id, "action_units") or [] if any(i["target"] == code for i in u["items"])]
        for u in units:
            d = dec2.get(u["unit_id"]) or {}
            st.caption(f"승인 ② {u['unit_id']}: {d.get('decision', '결정 전')}" + (f" ({d.get('by')})" if d.get("by") else ""))
        if not dec and not rx and not ups:
            st.caption("결정과 처방이 없습니다.")

    with tabs[4]:
        sessions = [s for s in iv.load_sessions(store, run_id) if s.account == code]
        if not sessions:
            st.caption("인터뷰 기록이 없습니다.")
        for s in sessions:
            st.markdown(f"**{s.route} · {s.status}**" + (" · 시연 대화(근거와 평가에서 뺌)" if s.demo else "")
                        + (f" · {s.owner_note}" if s.owner_note else ""))
            for t in s.turns:
                with st.chat_message("assistant" if t.role == iv.INTERVIEWER else "user"):
                    st.write(clean(t.text))
            if s.causes:
                st.caption("확인된 원인: " + "; ".join(f"{c['code']} '{clean(c['quote'])}'" for c in s.causes))


def breakthrough_link(store, run_id: str, code: str) -> None:
    """이 거래처가 속한 묶음의 돌파구로 가는 버튼(8부)."""
    from axagent.cases.tool import find_group
    from axagent.ui import nav

    cases = store.get(run_id, "breakthrough") or {}
    g = find_group(cases, customer_code=code)
    if g and "breakthrough" in nav.PAGES:
        st.page_link(nav.PAGES["breakthrough"], label=f"이 거래처 묶음의 돌파구 보기 · {g['key']}",
                     query_params={"run": run_id, "group": g["gid"]})


def sector_chart(store, run_id: str, code: str) -> None:
    """자기 매출(기준 달 100)과 자기 업종 지수를 겹친 선, 처방 실행 표시점, 분류와 고치기(24부). 섹터 정보가 없으면 그리지 않는다."""
    import plotly.graph_objects as go

    from axagent.ui import sector_page as sp

    idx, assign, vals = store.get(run_id, "sector_index"), store.get(run_id, "sector_assign") or {}, store.get(run_id, "sector_values") or {}
    a = assign.get(code)
    if not idx or not a or code not in vals or not a.get("industry"):
        return
    months = idx["months"]
    v = vals[code]
    first = next((m for m in months if v.get(m, 0) > 0), None)
    ind = idx["industries"].get(a["industry"]) or {}
    if not first or not ind:
        return
    own = {m: v.get(m, 0.0) / v[first] * 100 for m in months if m >= first}
    base = ind["index"].get(first) or 100.0
    flow = {m: ind["index"][m] / base * 100 for m in months if m >= first and m in ind["index"]}
    adj = (store.get(run_id, "sector_adjusted") or {}).get(code) or {}
    with theme.card("cust-sector"):
        theme.card_title("자기 매출과 업종 지수", f"{a.get('sector', '')} · {a['industry']} · {first} = 100 · 분류 {a.get('source', '')}"
                         + (" · 분류 확인 필요" if a.get("needs_check") else ""))
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=list(own), y=list(own.values()), name="이 거래처", line=dict(color=theme.COLORS["ink"], width=3),
                                 hovertemplate="%{y:.1f}"))
        fig.add_trace(go.Scatter(x=list(flow), y=list(flow.values()), name=f"{a['industry']} 업종 지수"
                                 + (" · 표본 적음" if ind.get("small") else ""),
                                 line=dict(color=theme.COLORS["teal"], width=2, dash="dot" if ind.get("small") else "solid"),
                                 hovertemplate="%{y:.1f}"))
        mk = [m for m in sp.execution_marks(store, run_id) if m in own]
        if mk:
            fig.add_trace(go.Scatter(x=mk, y=[own[m] for m in mk], mode="markers", name="처방 실행",
                                     marker=dict(symbol="triangle-up", size=12, color=theme.COLORS["primary"])))
        fig.update_layout(height=300, margin=dict(l=8, r=8, t=30, b=8), hovermode="x unified", paper_bgcolor="rgba(0,0,0,0)",
                          plot_bgcolor="#FFFFFF", legend=dict(orientation="h", y=1.15, x=0),
                          xaxis=dict(showspikes=True, spikemode="across", spikethickness=1, spikecolor="#888",
                                     gridcolor=theme.COLORS["grid"], tickformat=theme.KO_MONTH, hoverformat=theme.KO_MONTH),
                          yaxis=dict(side="right", gridcolor=theme.COLORS["grid"]), font=dict(family=theme.FONT, size=12))
        st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "displayModeBar": False}, key=f"custsec:{code}")
        if adj.get("adjusted") is not None:
            st.caption(f"{adj.get('period', '최근 3개월')}: 이 거래처 {adj['account'] * 100:+.1f}% · 흐름({adj['basis']}) "
                       f"{adj['flow'] * 100:+.1f}% · 업종 흐름 뺀 변화 {adj['adjusted'] * 100:+.1f}%"
                       + (f" · 평소 흔들림 {adj['state']}" if adj.get("state") else "") + (f" · {adj['kind']}" if adj.get("kind") else "")
                       + ". 분야 화면과 같은 기준(최근 3개월, 작년 같은 기간 대비). 위 '매출 지표 변화'는 최근 달 기준")
        st.caption(f"분류 근거: {a.get('basis', '')}. 고치려면 '분야' 화면의 '분류 고치기'")


def brief_section(store, run_id: str, code: str, ctype: str, rv) -> None:
    """방문 브리핑(10부): A4 한 쪽. 인쇄 화면과 PDF 내려받기. 이름은 역할별 실명·가명 규칙(revealer)을 따른다."""
    from axagent.brief import visit as bv
    from axagent.refdata import load_refdata

    with st.expander("방문 브리핑 (A4 한 쪽)", expanded=st.query_params.get("brief") == "1"):
        have = (store.get(run_id, "briefs") or {}).get(code)
        c = st.columns([1, 1, 4])
        make = c[0].button("브리핑 만들기" if not have else "다시 만들기", key=f"brief:{run_id}:{code}")
        if make:
            run = store.get_run(run_id)
            have = bv.get_or_build(store, run_id, code, llm=data.llm_for(run), ref=load_refdata(run["config"].get("assets_dir")),
                                   masker=_masker(store, run_id), refresh=bool(have))
        if not have:
            st.caption("만들면 왜 지금 이 거래처인지, 최근 변화, 고객의 말, 물어볼 질문 3개, 제안, 피할 표현을 한 장에 담습니다. "
                       "질문과 제안은 실제 모델일 때만 쓰고 검토 모델이 확인합니다.")
            return
        name = rv.customer(code, ctype)
        theme.html(bv.to_html(have, name))
        sig = bv.signal_detail(have)                   # 19부: 내부 점수와 검토에서 뺀 항목은 화면의 펼친 곳에만(PDF에는 없음)
        dropped = bv.review_dropped(have)
        d1, d2 = st.columns(2)
        if sig:
            with d1.expander("신호 점수(내부 지표)"):
                for x in sig:
                    st.caption(x)
        if dropped:
            with d2.expander(f"검토에서 뺀 항목 {len(dropped)}개"):
                for x in dropped:
                    st.caption(x)
                reasons = bv.review_reasons(have)
                if reasons:
                    st.caption("검토 사유: " + " / ".join(reasons))
        try:
            c[1].download_button("PDF 내려받기", bv.pdf_bytes(have, name), file_name=f"방문브리핑_{code}.pdf",
                                 mime="application/pdf", key=f"briefpdf:{run_id}:{code}")
        except RuntimeError as e:
            c[1].caption(f"PDF를 만들 수 없음({e}). 브라우저 인쇄로 저장하세요")
