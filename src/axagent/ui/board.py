"""성과판 (M15). 평가 결과를 건수와 함께 보이고, 발표 슬라이드에 옮길 표 한 장을 내려받게 한다."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axagent.decide import evaluate as ev
from axagent.ui import data, shell, theme


def _t(f: dict) -> str:
    return f["text"] + (" · 표본 적음" if f.get("small") and f.get("n") else "")


def render() -> None:
    store = data.open_store()
    rid = shell.header(store, "성과판", screen="board")
    rep = store.get(rid, "eval_report") if rid else None
    if not rep:
        st.info("아직 평가한 실행이 없습니다. 처방 카드와 검토가 끝나면 평가 단계가 돕니다." if not rid else
                "이 실행은 아직 평가 전입니다. 처방 카드와 검토가 끝나면 평가 단계가 돕니다. 위에서 다른 실행을 고르세요.")
    else:
        report(rep, rid, synthetic=data.synthetic_data(store.get_run(rid)))
    if rid and store.get(rid, "backtest"):
        backtest_card(store, rid)
    agreement_card(store)
    if rid:
        case_quality_card(store, rid)
        safeguard_card(store, rid)
    shell.settings(data.db_path())


def case_quality_card(store, rid: str) -> None:
    """사례 품질(8부): 링크 열림 비율, 근거 2건 이상 비율, 검토 통과율, 평균 관련도, 근거 부족 묶음 수, 회사 안 사례 기간 밖 유지."""
    from axagent.cases import quality as cq

    rb = next((store.get(r["run_id"], "recovery_backtest") for r in store.list_runs(50)
               if store.get(r["run_id"], "recovery_backtest")), None)
    q = cq.quality(store.get(rid, "breakthrough"), rb)
    if q is None:
        return
    with theme.card("bd-cases"):
        theme.card_title("사례 품질", f"시장 사례 조사 묶음 {q['groups']}개" + (" · 가상 모드라 조사 안 함" if q["virtual"] else ""))
        st.dataframe(pd.DataFrame(cq.rows(q)), hide_index=True, width="stretch")


def backtest_card(store, rid: str) -> None:
    """실데이터 백테스트(11/21 6부, axagent backtest). 기준일로 나눠 평가 기간 매출 하락을 정답으로 방법별 성능."""
    from axagent.analysis import backtest as bt

    r = store.get(rid, "backtest")
    c, p = r["criteria"], r["population"]
    with theme.card("bd-backtest"):
        if r.get("synthetic"):
            theme.html(synthetic_banner())
        theme.card_title("실데이터 백테스트", f"기준일 {c['cutoff']} · 평가 기간 {c['eval_months']}개월 · 모델을 부르지 않음")
        st.caption(f"정답: {c['label']} {c['drop'] * 100:.0f}% 이상 하락. 대상: 기준일 앞 주문 {c['min_orders']}건 이상 거래처 "
                   f"{p['n']}곳(정답 {p['positives']}곳, 이미 멈춘 {p['stopped_before']}곳 뺌). 신뢰구간은 부트스트랩 "
                   f"{c['bootstrap']}번 95%. 기준은 돌리기 전에 실행 기록에 남김"
                   + (f". 자료 부족(매출 3개월 변화 없음) {p['short_history']}곳" if p.get("short_history") else ""))
        if c.get("revised_after_eval"):
            st.warning(c["revised_after_eval"])
        sel = r.get("selection")
        if sel:
            st.caption(("학습 기간 안에서 고른 후보: " + sel["reason"]) if sel.get("ok") else sel["reason"])
            st.dataframe(pd.DataFrame(bt.selection_rows(sel)), hide_index=True, width="stretch")
        st.dataframe(pd.DataFrame(bt.table_rows(r["result"])), hide_index=True, width="stretch")
        if r["result"].get("diffs"):
            st.caption("짝지은 부트스트랩 차이(같은 표본으로 셈). 신뢰구간에 0이 들면 차이가 있다고 말하지 않습니다")
            st.dataframe(pd.DataFrame(bt.diff_rows(r["result"])), hide_index=True, width="stretch")
        if r.get("hidden"):
            with st.expander(f"숨은 문제만 (기준일에 매출 3개월 변화가 하락 기준보다 나쁘지 않던 {r.get('hidden_n', 0)}곳)"):
                st.dataframe(pd.DataFrame(bt.table_rows(r["hidden"])), hide_index=True, width="stretch")
                if r["hidden"].get("diffs"):
                    st.dataframe(pd.DataFrame(bt.diff_rows(r["hidden"])), hide_index=True, width="stretch")
        for sv in r.get("sensitivity") or []:
            with st.expander(f"사후 민감도: 하락 기준 {sv['drop'] * 100:.0f}% (본 결과의 기준이 아님, 정답 {sv['positives']}/{sv['n']}곳)"):
                st.caption("결과를 본 뒤 하락 기준만 바꿔 따로 돌림. " + sv["selection"]["reason"])
                st.dataframe(pd.DataFrame(bt.table_rows(sv["result"])), hide_index=True, width="stretch")
                st.dataframe(pd.DataFrame(bt.diff_rows(sv["result"])), hide_index=True, width="stretch")
        m = r["risk_model"]
        st.caption(f"새 위험 점수(로지스틱): {m['reason']}")


def agreement_card(store) -> None:
    """사람 확인 일치율(11/21). 이 DB의 실행 중 화면에서 결정한 승인만. 칸마다 'n건 중 m건', 10건 미만이면 표본 적음."""
    from axagent.review import agreement as ag

    a = ag.agreement(store, [r["run_id"] for r in store.list_runs(200)])
    with theme.card("bd-agree"):
        theme.card_title("사람 확인 일치율", "AI와 규칙 제안을 사람이 그대로 받은 비율 · 화면에서 결정한 승인만")
        if not a["runs"]:
            st.info(ag.EMPTY)
        per_row = 3                         # 13부: 다섯 칸을 한 줄에 두면 1280px에서 긴 이름이 잘려 세 칸씩 줄을 나눔
        cols = [c for i in range(0, len(a["stages"]), per_row) for c in st.columns(per_row)][:len(a["stages"])]
        for col, x in zip(cols, a["stages"]):
            col.metric(x["label"], "—" if x["rate"] is None else f"{x['rate'] * 100:.0f}%",
                       help="매핑은 제안한 열 짝짓기, 원인 코딩은 사람이 본 무작위 표본, 지식은 포함·제외, 설문은 AI가 쓴 문항"
                            "(회사 고정 문항 제외), 승인 ②는 결정한 처방 단위(안내문을 고치거나 반려하면 불일치) 기준")
            col.caption((f"{x['n']}건 중 {x['m']}건" if x["n"] else "집계할 건 없음") + (" · 표본 적음" if 0 < x["n"] < ag.SMALL else ""))
        c1, c2 = st.columns(2)
        c1.metric("검토 에이전트가 반려한 카드", f"{a['review_rejected']}장")
        c2.metric("사람이 AI 결정을 뒤집은 건수", f"{a['flipped']}건",
                  help="반려한 승인 카드와 승인 ②에서 반려한 처방 단위")
        c2.caption(f"반려한 승인 카드 {a['flipped_cards']}장, 승인 ②에서 반려한 처방 단위 {a['flipped_units']}개")
        st.caption(f"집계한 실행 {len(a['runs'])}개. 화면 없이 자동으로 승인된 실행 {len(a['skipped'])}개는 뺐습니다(시연 DB를 "
                   "만들 때나 터미널로 승인한 실행). 승인함에서 카드를 연 기록이 있는 승인만 셉니다.")


def safeguard_card(store, rid: str) -> None:
    """AI 안전장치 작동 기록(11/21). 이 실행에서 실제로 작동한 횟수. 예시는 가린 뒤의 글만."""
    from axagent.review import safeguards as sg

    items = sg.safeguards(store, rid)
    with theme.card("bd-guard"):
        theme.card_title("AI 안전장치 작동 기록", data.run_label(rid))
        for row in (items[:4], items[4:]):
            cols = st.columns(4)
            for col, x in zip(cols, row):
                col.metric(x["label"], f"{x['n']}건")
                parts = [f"{k} {v}" for k, v in x["by"].items() if v]
                if parts:
                    col.caption(", ".join(parts))
                if x["note"]:
                    col.caption(x["note"])
        for x in items:
            with st.expander(f"예시 · {x['label']} ({x['n']}건)"):
                st.text(x["example"] or ("작동한 일이 없습니다." if not x["n"] else "예시로 보일 글이 없습니다."))
        st.caption("예시는 가린 뒤의 글(표준 표, 열 요약의 가린 예시, 코드가 남긴 이유)만 보입니다. 원래 개인정보는 보이지 않습니다.")


SYNTHETIC = "가상 데이터 흐름 확인용 · 정답을 우리가 심은 데이터라 성능 주장 아님"


def synthetic_banner() -> str:
    c = theme.COLORS
    return (f'<div style="background:{c["virtual_bg"]};color:{c["virtual_text"]};border-radius:6px;padding:14px 18px;'
            f'margin:0 0 12px 0;font-size:1.35rem;font-weight:700;line-height:1.4">{theme.esc(SYNTHETIC)}</div>')


def report(rep: dict, rid: str, *, synthetic: bool = False) -> None:
    with theme.card("bd-head"):
        sel, rx, cause, oth = rep["selection"], rep["rx"], rep["cause"], rep["others"]
        st.caption(f"평가 방식 {rep.get('method')} · 평가 회차 {', '.join(rep.get('eval_rounds') or []) or '없음'} · "
                   f"N(D3 상한) {sel['n']}곳 · 오케스트레이터 {rep.get('orchestrator_mode') or ''}. 모든 비율에 건수를 붙였고, "
                   f"평가 건수가 {ev.SMALL_SAMPLE}건보다 적으면 '표본 적음'으로 표시합니다.")
        for n in rep.get("notes") or []:
            st.warning(n)

    with theme.card("bd-slide"):
        if synthetic:
            theme.html(synthetic_banner())
        st.subheader("발표용 표")
        fbs = rep.get("fallbacks") or []
        for n in ev.fallback_notes(fbs):
            st.error(n)
        for n in ev.setting_notes(fbs):
            st.info(n)
        rows = ev.mark_fallbacks([dict(r) for r in rep["slide"]], fbs)    # 저장된 표의 표시를 실패와 설정으로 나눠 다시 붙임
        notes = ([SYNTHETIC] if synthetic else []) + ev.fallback_notes(fbs) + ev.setting_notes(fbs)
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        c1, c2 = st.columns(2)
        c1.download_button("표 내려받기 (CSV)", ev.slide_csv(rows).encode("utf-8-sig"), file_name=f"{rid}_성과표.csv",
                           mime="text/csv", key="dl_csv")
        c2.download_button("표 내려받기 (마크다운)", ev.slide_markdown(rows, notes).encode("utf-8"),
                           file_name=f"{rid}_성과표.md", mime="text/markdown", key="dl_md")
        st.caption("비교 기준은 행마다 적었습니다. 숨은 문제 찾기는 회사가 지금 설문을 보는 방식(설문 만족도 낮은 순), "
                   "처방과 원인은 규칙 기반 추천입니다.")

    with theme.card("bd-select"):
        st.subheader("숨은 문제 찾기")
        st.write(f"학습 기간 끝에 매출 하락이 없던 거래처 {sel['pool']}곳 중, 평가 회차에 무응답이거나 매출 지표가 기준 이상 "
                 f"떨어진 곳 {sel['positives_n']}곳({', '.join(sel['positives']) or '없음'}). 각 방법이 상위 {sel['n']}곳을 골랐을 때:")
        ag, un = sel["agent"], sel["unranked_positives"]

        def row(name, v):
            return {"방법": name, "고른 거래처": ", ".join(v.get("picked") or []) or (v.get("note") or ""),
                    "맞힌 거래처": ", ".join(v.get("hits") or []), "정밀도": _t(v["precision"]), "재현율": _t(v["recall"])}

        st.markdown(f"점수로 넓게 잡기 · 상위 {sel['n']}곳")
        st.dataframe(pd.DataFrame([row(f"사각지대 점수 상위 {sel['n']}곳 (코드 순위)", sel["methods"]["사각지대 점수 상위"]),
                                   row(f"설문 만족도 낮은 순 {sel['n']}곳", sel["methods"]["설문 만족도 낮은 순"]),
                                   row("무작위", sel["methods"]["무작위"])]), hide_index=True, width="stretch")
        st.markdown(f"에이전트가 조사해서 걸러내기 · 관찰 유지가 아닌 결정 {ag['k']}곳 (같은 수로 비교)")
        st.dataframe(pd.DataFrame([row(f"에이전트 판단 {ag['k']}곳", ag["agent"]),
                                   row(f"설문 만족도 낮은 순 {ag['k']}곳", ag["설문 만족도 낮은 순"]),
                                   row("무작위", ag["무작위"])]), hide_index=True, width="stretch")
        st.error(f"설문 만족도 순으로는 볼 수 없는 정답 거래처 {un['rate']['text']}: {', '.join(un['codes']) or '없음'} "
                 f"(진단 회차 무응답). 사각지대 점수 상위가 이 중 {len(un['blind_caught'])}곳, 에이전트 판단이 "
                 f"{len(un['agent_caught'])}곳을 잡음. 설문 점수만 보는 방식은 무응답 고객을 놓칩니다.")
        k = sel["known"]
        st.write(f"확인된 문제(학습 기간 끝에 이미 하락) {k['n']}곳은 따로 셉니다. 평가 기간에도 하락이 이어진 곳 "
                 f"{_t(k['rate'])}: {', '.join(k['continued']) or '없음'}")

    with theme.card("bd-rx"):
        st.subheader("처방 적중")
        st.write(f"평가 기간에 '성공'으로 적힌 사례 {rx['cases']}건의 액션이 추천 첫 번째, 상위 3개에 들었는지.")
        def t3(v):
            t = v["top3_meaningful"]
            return (_t(t) if t["n"] else "비교 의미 없음") + (f" · 후보 3개 이하 {v['top3_excluded']}건 뺌"
                                                           if v["top3_excluded"] else "")

        st.dataframe(pd.DataFrame([{"방법": m, "첫 번째 추천": _t(v["top1"]), "상위 3개 (후보 4개 이상만)": t3(v),
                                    "비고": v.get("note", "")} for m, v in rx["methods"].items()]),
                     hide_index=True, width="stretch")
        rows = []
        for m in ("AI", "규칙 기반"):
            for r in rx["methods"][m].get("rows") or []:
                rows.append({"방법": m, "원인|유형": r["case"], "성공한 액션": r["action"], "추천 상위 3개": ", ".join(r["ranking"]),
                             "후보 수": rx["pools"].get(r["case"], 0), "첫 번째": "맞음" if r["top1"] else "",
                             "상위 3개": ("맞음" if r["top3"] else "") if r.get("top3_meaningful") else "비교 의미 없음"})
        if rows:
            with st.expander("사례별 (후보가 적으면 상위 3개는 쉽게 맞으므로 후보 수를 함께 봅니다)"):
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    with theme.card("bd-cause"):
        st.subheader("원인 적중")
        st.write(f"AI가 처방한 거래처 중 평가 회차 응답에서 원인 코드가 나온 {cause['evaluable']}곳. 처방한 원인이 거기 나왔는지.")
        st.dataframe(pd.DataFrame([{"방법": m, "적중": _t(v["hit"]), "맞힌 거래처": ", ".join(v.get("hits") or []),
                                    "비고": v.get("note", "")} for m, v in cause["methods"].items()]),
                     hide_index=True, width="stretch")

    with theme.card("bd-others"):
        st.subheader("관찰 유지와 인터뷰")
        st.write(f"관찰 유지: 점수 상위 후보 {_t(oth['watch_top'])}, 무작위 후보 {_t(oth['watch_random'])}. 점수 상위 후보에서도 "
                 f"관찰 유지가 많으면 사각지대 점수가 약하다는 근거입니다. 인터뷰로 간 거래처 {oth['interviews']}곳"
                 + (f" ({', '.join(oth['interview_codes'])})" if oth["interview_codes"] else "")
                 + ". 백테스트에서는 인터뷰를 실제로 보낼 수 없어 결과에 따로 표시합니다.")
