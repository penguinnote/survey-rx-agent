"""기대와 실제 (U2). 처방별 예상 효과 범위(M9)와 다음 회차 결과, 개인 고객 발송은 대조군과 비교.

본선 이틀 안에는 다음 회차 실제 자료가 없다. 시연 실행에서 '시간 앞당기기'로 만든 결과는 가상이며, 숫자와 그래프마다
'가상 결과 예시'를 붙인다. 처방 결과는 예상 범위 안에서 기대값 둘레로 위아래로 흔들리게, 대조군 차이는 레버 증가율 하한의 절반으로 작게 심었다."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from axagent.decide.followup import VIRTUAL
from axagent.ui import data, shell, theme


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "기대와 실제", screen="results")
    if not run_id or not store.get(run_id, "action_plan"):
        st.info("액션플랜이 확정된 실행이 없습니다." if not run_id else
                "이 실행은 아직 액션플랜이 확정되지 않았습니다(승인 ② 전). 위에서 다른 실행을 고르세요.")
        return
    rv = data.revealer(store, run_id)
    tf = store.get(run_id, "time_forward")
    if not tf:
        st.info("다음 회차 결과가 아직 없습니다. 실제 다음 회차 자료가 들어오면 여기에 나란히 보입니다. "
                "시연 실행은 '실행 재생'의 시간 앞당기기로 가상 결과를 만들 수 있습니다.")
        rows = (store.get(run_id, "action_plan") or {}).get("rows") or []
        with theme.card("res-plan"):
            st.dataframe(pd.DataFrame([{"대상": rv.customer(r["대상"], r.get("고객 유형")), "액션": r["액션"], "기한": r["기한"]}
                                       for r in rows]), hide_index=True, width="stretch")
        field_card(store, run_id)
        return
    st.warning(f"다음 회차 결과는 모두 {VIRTUAL}입니다(시연 실행의 시간 앞당기기). 실제 효과가 아닙니다.")
    eff = [e for e in tf["effects"] if "_v" in e]
    effects_card(tf, eff, rv, store, run_id)
    control_card(store, run_id, tf)
    own_card(store, run_id)
    field_card(store, run_id)


def exec_labels(store, run_id: str, tf: dict) -> dict[tuple, str]:
    """(대상, 액션, 출처) → 실행함 / 실행함(가상) / 승인만(33부). 실행 기록이 있으면 실행함."""
    from axagent.track import loop

    ex = loop.executed_keys(store, run_id)
    out = {}
    for e in tf.get("executed") or []:
        src = e.get("출처") or loop.ROUND
        key = loop.rx_key(e.get("_run") or run_id, e["대상"], str(e["액션"]).split(" ")[0])
        out[(e["대상"], e["액션"], src)] = loop.exec_label(key, e.get("실행"), ex)
    return out


def own_card(store, run_id: str) -> None:
    """우리 처방 결과(33부 추가): 실행한 처방의 결과 사례와, 이 사례가 들어간 뒤 다음 처방의 성공 가능성."""
    from axagent.decide.prescribe import SuccessRule
    from axagent.refdata import load_refdata
    from axagent.track import loop

    cases = store.get(run_id, "rx_outcome_cases") or []
    with theme.card("res-own"):
        theme.card_title("우리 처방 결과", "실행한 처방의 다음 회차 결과를 사례로 저장 · 다음 처방부터 성공 가능성에 셈")
        if not cases:
            st.caption("실행함 표시가 있고 결과가 있는 처방이 없습니다.")
            return
        lib = (store.get(run_id, "case_library") or {}).get("cases") or store.get(run_id, "cases") or []
        own = loop.own_cases(store, run_id, virtual_ok=loop.showcase(store.get_run(run_id)["config"]))
        rule = SuccessRule.from_ref(load_refdata(store.get_run(run_id)["config"].get("assets_dir")))
        rows = []
        for c in cases:
            pv = loop.success_preview(lib, own, c["cause_codes"], c["action_ids"][0], rule)
            rows.append({"거래처": c["target"], "액션": c["action_ids"][0], "원인": ", ".join(c["cause_codes"]),
                         "출처": c.get("rx_source"), "기대(월, 원)": (f"{c['expected']['lo']:,.0f}~{c['expected']['hi']:,.0f}"
                                                              if c["expected"].get("lo") is not None else "—"),
                         "실제(월, 원)": "—" if c.get("actual") is None else f"{c['actual']:,.0f}",
                         "판정": c["result"] + (" (가상)" if c.get("virtual") else ""),
                         "다음 처방 때 성공 가능성": f"{pv['before'] * 100:.0f}% → {pv['after'] * 100:.0f}%",
                         "근거": c.get("basis", "")})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("판정: 대조군 비교가 있으면 그 차이, 아니면 실제가 기대 범위 하한 이상이면 성공, 미만이면 실패, 측정을 못 하면 "
                   f"모름(세지 않음). 시간 앞당기기로 만든 결과는 {VIRTUAL}라 '가상'을 붙이고 시연 실행에서만 셉니다.")


def field_card(store, run_id: str) -> None:
    """'우리가 실제로 한 일'(8부). 기록은 결과(다음 회차 실제 또는 시간 앞당기기의 가상 결과, 구분 표시)와 함께 저장되고,
    다음 실행의 회사 안 사례에 '현장 기록' 출처로 나온다."""
    from axagent.ui.breakthrough_page import add_field_record

    plan_rows = (store.get(run_id, "action_plan") or {}).get("rows") or []
    targets = sorted({r["대상"] for r in plan_rows if r.get("대상")})
    with theme.card("res-field"):
        theme.card_title("우리가 실제로 한 일", "현장 기록 · 다음 실행의 회사 안 사례에 나옴")
        for r in store.get(run_id, "field_actions") or []:
            res = r.get("result") or {}
            st.caption(f"{r['date']} · {r['role']} · {r['unit_kind']} {r['unit']}: {r['text']}"
                       + (f" · 결과({res.get('kind')}): {res.get('value')}" if res else ""))
        if not targets:
            return
        with st.form(key=f"res-field:{run_id}", clear_on_submit=True):
            c = st.columns([2, 4])
            unit = c[0].selectbox("거래처", targets)
            text = c[1].text_input("한 일(짧게)")
            if st.form_submit_button("기록 저장") and text.strip():
                add_field_record(store, run_id, unit_kind="거래처", unit=unit, group_key="", text=text, role=shell.role())
                st.success("현장 기록을 저장했습니다.")


def range_chart(eff: list[dict]) -> alt.LayerChart:
    """처방마다 예상 범위(띠)와 결과(점). 범위와 결과를 나란히 보이되 쌓지 않는다(쌓으면 합계처럼 보임)."""
    c = theme.COLORS
    df = pd.DataFrame([{"처방": f"{e['대상']} {e['액션'].split(' ')[0]}", "lo": e["_lo"], "hi": e["_hi"], "v": e["_v"],
                        "low": e["_v"] < (e["_lo"] + e["_hi"]) / 2} for e in eff])
    y = alt.Y("처방:N", sort=None, title=None, axis=alt.Axis(labelLimit=200))
    rng = alt.Chart(df).mark_bar(color=c["teal"], opacity=0.25, cornerRadius=3, height=12).encode(
        y=y, x=alt.X("lo:Q", title=None, axis=alt.Axis(format=",.0f")), x2="hi:Q",
        tooltip=[alt.Tooltip("처방:N"), alt.Tooltip("lo:Q", title="예상 하한(원)", format=",.0f"),
                 alt.Tooltip("hi:Q", title="예상 상한(원)", format=",.0f")])
    pts = alt.Chart(df).mark_point(filled=True, fill=c["card"], size=60, strokeWidth=2).encode(
        y=y, x="v:Q", color=alt.condition("datum.low", alt.value(c["red"]), alt.value(c["teal"])),
        tooltip=[alt.Tooltip("처방:N"), alt.Tooltip("v:Q", title=f"결과(원) · {VIRTUAL}", format=",.0f")])
    return alt.layer(rng, pts).properties(height=alt.Step(28))


def effects_card(tf: dict, eff: list[dict], rv, store=None, run_id: str | None = None) -> None:
    labels = exec_labels(store, run_id, tf) if store is not None else {}
    with theme.card("res-effects"):
        st.markdown(f"**처방별 예상 효과 범위와 다음 회차 결과 ({VIRTUAL})**")
        st.dataframe(pd.DataFrame([{"대상": rv.customer(e["대상"]), "액션": e["액션"], "출처": e.get("출처") or "회차",
                                    "실행": labels.get((e["대상"], e["액션"], e.get("출처") or "회차"), ""),
                                    "예상 효과(월, 원)": e["예상 효과(월, 원)"],
                                    f"다음 회차 결과(월, 원) · {VIRTUAL}": e["가상 결과(월, 원)"]} for e in tf["effects"]]),
                     hide_index=True, width="stretch")
        st.caption("실행: 할 일을 완료해 실행 기록이 있으면 '실행함', 시간 앞당기기의 가상 실행이면 '실행함(가상)', 없으면 '승인만'. "
                   "성공 가능성 사례에는 실행함만 셉니다.")
        if eff:
            st.markdown(f"**예상 범위와 결과 · {VIRTUAL}** (월, 원)")
            theme.chart(range_chart(eff))
            st.caption(f"그래프의 '결과'는 {VIRTUAL}입니다. 예상 범위 안에서 기대값 둘레로 위아래로 뽑았습니다. "
                       "띠는 예상 하한~상한, 점은 결과(범위 가운데보다 낮으면 빨강)입니다.")


def control_card(store, run_id: str, tf: dict) -> None:
    with theme.card("res-control"):
        st.markdown(f"**개인 고객 발송: 보낸 쪽과 대조군 ({VIRTUAL})**")
        ctl = tf.get("control")
        if not ctl:
            st.caption("대조군이 없습니다(개인 고객 발송 대상이 설정값 표의 '대조군 최소 대상 수'보다 적음).")
            return
        from axagent.decide.followup import SMALL_SAMPLE, small_sample
        from axagent.refdata import K, load_refdata

        min_n = ctl.get("최소 인원") or load_refdata(store.get_run(run_id)["config"].get("assets_dir")).th.int(K.CONTROL_JUDGE_MIN)
        small = small_sample(ctl["보낸 쪽"], ctl["대조군"], min_n)
        if small:
            st.warning(f"{SMALL_SAMPLE}: 보낸 쪽 {ctl['보낸 쪽']}명, 대조군 {ctl['대조군']}명. 한쪽이라도 {min_n}명(설정값 표 "
                       f"'{K.CONTROL_JUDGE_MIN}')보다 적으면 차이가 보여도 처방 효과로 읽을 수 없습니다.")
        c1, c2, c3 = st.columns(3)
        c1.metric(f"보낸 쪽 {ctl['보낸 쪽']}명 · 1인 평균 ({VIRTUAL})", f"{ctl['보낸 쪽 1인 평균']}팩")
        c2.metric(f"대조군 {ctl['대조군']}명 · 1인 평균 ({VIRTUAL})", f"{ctl['대조군 1인 평균']}팩")
        c3.metric(f"차이 ({VIRTUAL})" + (f" · {SMALL_SAMPLE}" if small else ""), f"{ctl['차이']:+}팩")
        st.markdown(f"**보낸 쪽과 대조군 · {VIRTUAL}**")
        g = pd.DataFrame({"그룹": [f"보낸 쪽 {ctl['보낸 쪽']}명 ({VIRTUAL})", f"대조군 {ctl['대조군']}명 ({VIRTUAL})"],
                          "1인 평균": [ctl["보낸 쪽 1인 평균"], ctl["대조군 1인 평균"]]})
        base = alt.Chart(g).encode(y=alt.Y("그룹:N", sort=None, title=None, axis=alt.Axis(labelLimit=260)))
        theme.chart(alt.layer(base.mark_bar(cornerRadiusEnd=3, height=22).encode(
            x=alt.X("1인 평균:Q", title=None), color=alt.Color("그룹:N", legend=None,
                                                             scale=alt.Scale(range=[theme.COLORS["teal"], theme.COLORS["gray"]]))),
            base.mark_text(align="left", dx=4).encode(x="1인 평균:Q", text=alt.Text("1인 평균:Q", format=",.2f")))
            .properties(height=alt.Step(36), title="1인 평균 (팩)"))
        st.caption(f"심은 차이는 레버 증가율 하한의 절반({ctl['심은 차이 비율']:.1%})입니다. {VIRTUAL}.")
