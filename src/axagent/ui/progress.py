"""회차 진행판. 실행이 어느 단계인지, 누구의 승인을 기다리는지, 호출 수와 비용 누적을 보인다."""

from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from axagent.decide.evidence import drop_evidence_ids
from axagent.decide.review import rejected_text
from axagent.llm.budget import ESTIMATE_RANGE
from axagent.llm.client import REPLAY
from axagent.llm.demo import DEMO
from axagent.ui import data, shell, theme


def retry_button(store, run_id: str, run: dict) -> None:
    """규칙 대체로 끝난 처방 카드만 다시 쓰기(11/21 3부 D). 잠금, 승인 ② 전, 비용 검사 규칙은 pipelines/retry.py가 지킨다."""
    from axagent.pipelines.retry import RetryRefused, fallback_units, retry_fallbacks
    from axagent.state.machine import RunLocked

    u = fallback_units(store, run_id)
    if u["other"]:
        st.caption("다시 돌리기 버튼으로 다시 돌리지 않는 규칙 대체: " + ", ".join(u["other"])
                   + ". 그 단계 승인 카드를 반려하면 그 단계부터 다시 돕니다(다른 단위 결과도 함께 바뀜).")
    if not u["cards"]:
        return
    if st.button(f"규칙 대체 카드 {len(u['cards'])}장 다시 돌리기", key=f"retry_fb:{run_id}",
                 help="모델 호출이 실패해 글 없이 남은 처방 카드만 다시 씁니다. 승인 ② 뒤에는 다시 쓰지 않습니다"):
        try:
            with st.spinner("다시 쓰는 중"):
                r = retry_fallbacks(store, data.llm_for(run), run_id, by=shell.user())
            st.session_state["flash"] = r["message"]
            st.rerun()
        except (RetryRefused, RunLocked) as e:
            st.error(str(e))


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "회차 진행판")
    if msg := st.session_state.pop("flash", None):
        st.success(msg)
    new_run(store)
    rows = data.run_rows(store)
    if not rows:
        st.info("아직 실행이 없습니다. 위에서 파일을 올려 새 실행을 시작하세요.")
        return
    with theme.card("pg-runs"):
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    ids = [r["실행"] for r in rows]
    rid = run_id if run_id in ids else ids[0]
    running = store.get_run(rid)["status"] == "running"
    # 진행 중이면 이 부분만 4초마다 새로 읽는다
    st.fragment(run_every=4 if running else None)(view)(rid)


REPLAY_NOTE = ("승인 뒤 단계는 미리 실제 모델로 만들어 둔 응답을 다시 씁니다(인터넷과 비용 없이 같은 결과). 캐시에 없을 때만 "
               "시연용 모델로 내려가고 그때는 표시가 뜹니다. 키와 인터넷이 있으면 캐시에 없는 호출은 실제 모델을 먼저 부릅니다.")


def view(run_id: str) -> None:
    store = data.open_store()
    run = store.get_run(run_id)
    pipe = data.pipeline_of(run)
    with theme.card("pg-status"):
        st.subheader(f"{data.run_label(run_id)} · {data.STATUS_KO.get(run['status'], run['status'])}")
        st.write(data.status_sentence(store, run, pipe))
        replay = run["config"].get("llm_provider") == REPLAY
        if (rg := run["config"].get("real_generated")):
            after = (REPLAY_NOTE if replay else                  # 20부: 결정 2(응답 캐시 재생)에 맞춘 문구
                     "화면에서 승인해 이어지는 단계는 시연용 가상 LLM으로 돌아 실제 API를 부르지 않습니다.")
            st.caption(f"고정본: 지금까지의 AI 단계는 실제 모델({rg.get('default_model', '')}, 검토·설문·안내문 "
                       f"{(rg.get('step_models') or {}).get('review', '')})로 만들었습니다({rg.get('at', '')}). 가상 고객 쪽은 "
                       "정해진 답입니다. " + after)
        elif replay:
            st.caption("응답 캐시 재생 실행입니다. " + REPLAY_NOTE)
        elif run["config"].get("llm_provider") == DEMO:
            st.caption("시연용 가상 LLM으로 도는 실행입니다. 실제 API를 부르지 않습니다.")
        if run["status"] == "failed":
            st.error(run.get("error") or "오류")
        if notes := data.fallback_notes(store, run_id):
            st.warning("규칙 대체로 낸 결과나 모델 실패로 사람에게 넘긴 일이 있습니다.\n\n" + "\n".join(f"- {n}" for n in notes))
            retry_button(store, run_id, run)
        if run["status"] in ("failed", "running") and not store.lock_holder(run_id):
            if st.button("다시 실행", key=f"rerun:{run_id}"):
                data.start_worker(run_id)
                st.session_state["flash"] = "작업자를 다시 띄웠습니다."
                st.rerun()

        if pipe:
            st.markdown("**단계**")
            st.dataframe(pd.DataFrame(data.step_states(store, run, pipe)), hide_index=True, width="stretch")

    agents_card(store, run_id)                   # 31부: 에이전트별 요약
    with theme.card("pg-usage"):
        st.markdown("**호출과 비용**")
        usage = data.usage_by_step(store, run_id)
        tot, cap = data.totals(usage), data.caps()
        c1, c2 = st.columns(2)
        c1.progress(min(1.0, tot["calls"] / cap["calls"]) if cap["calls"] else 0.0,
                    text=f"LLM 호출 {tot['calls']:.0f}번 / 상한 {cap['calls']:.0f}번")
        c2.progress(min(1.0, tot["cost"] / cap["cost"]) if cap["cost"] else 0.0,
                    text=f"비용 ${tot['cost']:.4f} / 상한 ${cap['cost']:.2f}")
        if usage:
            from axagent.ui.agent_trace import task_ko

            st.dataframe(pd.DataFrame([{"단계": task_ko(u["task"]), "호출": u["calls"], "캐시 적중": u["cached"], "오류": u["errors"],
                                        "입력 토큰": u["input_tokens"], "출력 토큰": u["output_tokens"],
                                        "비용($)": round(u["cost_usd"] or 0, 4)} for u in usage]),
                         hide_index=True, width="stretch")
        est = store.get(run_id, "run_estimate")
        if est:
            lo, hi = ESTIMATE_RANGE
            cost = est.get("cost")
            rng = f"${cost * lo:.3f} ~ ${cost * hi:.3f}" if cost is not None else "가격 모름"
            st.caption(f"실행 전 예상(가정): 남은 단계 호출 {est['calls']}번, 비용 "
                       f"{'$%.3f' % cost if cost is not None else '가격 모름'} (범위 {rng}). "
                       "가정: 호출당 토큰 수(11/19 실측 포함), 검토는 최대 수정 횟수까지 다 씀")

    profiles = store.get(run_id, "data_profiles") or []
    book = store.get(run_id, "response_book") or {}
    if profiles or book:
        with theme.card("pg-data"):
            st.markdown("**데이터 요약**")
            if profiles:
                st.dataframe(pd.DataFrame([{
                    "유형": p["customer_type"], "모드": p["mode"],
                    "연결률": "해당 없음" if p["link_rate"] is None else f"{p['link_rate'] * 100:.0f}%",
                    "학습 회차": ", ".join(p["train_rounds"]), "평가 회차": ", ".join(p["eval_rounds"]),
                    "계절 보정": p["seasonal_method"] or "해당 없음"} for p in profiles]),
                    hide_index=True, width="stretch")
            if book.get("rounds"):
                st.dataframe(pd.DataFrame([{
                    "회차": r, "제출": s.get("submissions"), "통과": s.get("passed"), "걸림": s.get("flagged"),
                    "사유": ", ".join(f"{k} {v}" for k, v in (s.get("reasons") or {}).items())}
                    for r, s in book.get("stats", {}).items()]), hide_index=True, width="stretch")

    if run_id and store.get_run(run_id)["config"].get("base_run"):      # 9부: 이어 붙이기 실행 사슬
        from axagent.track.append import chain

        st.caption("실행 사슬(이어 붙이기): " + " → ".join(chain(store, run_id)))
    cases = store.get(run_id, "breakthrough") or {}
    if cases.get("groups") is not None and "breakthrough" in nav_pages():
        from axagent.cases.step import summarize

        with theme.card("pg-cases"):
            st.markdown(f"**사례 조사** · {summarize(cases)}" + (" · 가상 모드라 시장 사례 조사 안 함" if cases.get("virtual") else ""))
            gs = [g for g in cases.get("groups") or [] if g.get("investigate")]
            cols = st.columns(min(3, len(gs))) if gs else []
            for k, g in enumerate(gs[:6]):
                cols[k % len(cols)].page_link(nav_pages()["breakthrough"], label=f"돌파구: {g['key']}",
                                              query_params={"run": run_id, "group": g["gid"]})
    risk = store.get(run_id, "risk_model") or {}
    if risk:
        with theme.card("pg-risk"):
            from axagent.analysis import backtest as bt

            st.markdown(f"**후보 순위에 쓴 점수: {risk.get('kind', '')}**")
            st.caption(risk.get("reason") or "")
            sel = risk.get("selection")
            if sel and sel.get("ok"):
                ck = sel["check"]
                st.caption(f"후보 비교(설정 {risk.get('mode', '')}): 학습 기간 안 확인 구간({ck['features_at']} 앞 신호, "
                           f"{ck['labels']} 하락 {ck['positives']}/{ck['n']}곳)에서 AUC를 비교. "
                           + (f"고르는 기준은 숨은 문제 {ck['hidden_n']}곳 AUC, 전체는 참고. 자료 부족 {ck['short_history']}곳"
                              f"({ck['short_share'] * 100:.0f}%)은 중앙값으로 채움. " if "hidden_n" in ck else "")
                           + "평가 기간 자료는 쓰지 않음")
                st.dataframe(pd.DataFrame(bt.selection_rows(sel)), hide_index=True, width="stretch")
            w = ((risk.get("model") or {}).get("weights")) or {}
            if w:
                m = risk["model"]
                st.caption(f"새 위험 점수: 학습용 거래처 {m['n_train']}곳, 하락 사례 {m['positives']}건. 신호는 {m['fit_cut']} 앞 자료, "
                           f"정답은 {m['label_window']} 매출 하락. 평가 기간 자료는 쓰지 않음")
                st.dataframe(pd.DataFrame([{"신호": k, "가중치(표준화 기준)": round(v, 3), "방향": "위험을 올림" if v > 0 else "위험을 내림"}
                                           for k, v in sorted(w.items(), key=lambda kv: -abs(kv[1]))]),
                             hide_index=True, width="stretch")

    decisions = store.get(run_id, "orchestrator_decisions") or []
    if decisions:
        with theme.card("pg-decisions"):
            log = store.get(run_id, "orchestrator_log") or {}
            rv = data.revealer(store, run_id)
            st.markdown("**오케스트레이터 결정 (읽기 전용)**")
            if log.get("partial"):
                st.warning(f"비용 상한으로 일부만 처리됨. 처리하지 못한 대상은 '확인 필요'로 남겼습니다 "
                           f"(묶음 {', '.join(map(str, log.get('budget_stopped_batches') or []))}).")
            st.caption(f"{log.get('mode', '')} 제안 · 모델 호출 {log.get('model_calls', 0)}번 · 비용 ${log.get('cost', 0):.4f} · "
                       f"'다음 설문에서 확인'과 인터뷰 {log.get('deep_used', 0)}곳 / D3 상한 {log.get('cap', 0)}곳. "
                       "고객에게 나가는 일은 승인 ②에서 사람이 정합니다.")
            w = log.get("watch") or {}
            if w:
                st.caption(f"관찰 유지(조치 없음): 점수 상위 후보 {w.get('top', 0)}/{w.get('top_total', 0)}곳, "
                           f"무작위 후보 {w.get('random', 0)}/{w.get('random_total', 0)}곳. "
                           "점수 상위 후보에서도 관찰 유지가 많으면 사각지대 점수가 약하다는 뜻입니다.")
            from axagent.ui import customer as cu

            idx = cu.index_of(store, run_id)
            st.dataframe(pd.DataFrame([{
                "상세": cu.url(run_id, idx[f["target"]]) if f["target"] in idx else None,
                "근거": f"/evidence?run={run_id}&k=결정:{f['target']}",
                "대상": rv.customer(f["target"], f.get("customer_type")) if f["kind"] == "거래처" else f["target"],
                "결정": f.get("action") or f["status"], "상태": f["status"],
                "판단": "코드 판단(D4 충족)" if f.get("proposed_by") == "코드" else f"{f.get('proposed_by', '')} 제안",
                "갈래": f.get("route") or "", "이유": drop_evidence_ids(f.get("reason") or ""),
                "코드가 바꾼 이유": " / ".join(f.get("changes") or f.get("problems") or []),
                "근거 출처": ", ".join(f.get("sources") or []),
                "근거 원문(가린 글)": rv.text(" / ".join(e["text"] for e in (f.get("evidence") or [])[:2])),
                "후보 몫": "무작위" if f.get("random_pick") else "점수 상위" if f["kind"] == "거래처" else "",
                "확인 필요": " / ".join(f.get("checks") or []),
                "조사하고 판단함": "예" if f.get("investigated") else "",
                "부른 도구": ", ".join(f.get("tools") or [])} for f in decisions]), hide_index=True, width="stretch",
                column_config={"상세": st.column_config.LinkColumn("상세", display_text="고객 상세"),
                               "근거": st.column_config.LinkColumn("근거", display_text="근거 따라가기")})

    prescriptions(store, run_id)
    cards(store, run_id)
    action_plan(store, run_id)

    appr = store.approvals(run_id)
    if appr:
        with theme.card("pg-approvals"):
            st.markdown("**승인 기록**")
            ko = {"pending": "대기", "approved": "승인", "rejected": "반려"}
            st.dataframe(pd.DataFrame([{
                "단계": a["step"], "담당": a.get("approver") or "", "결과": ko.get(a["status"], a["status"]),
                "결정한 사람": a.get("decided_by") or "", "사유": a.get("comment") or "",
                "요청": time.strftime("%m-%d %H:%M", time.localtime(a["created_at"]))} for a in appr]),
                hide_index=True, width="stretch")
    with theme.card("pg-events"):
        with st.expander("사건 기록"):
            ev = store.events(run_id)[-40:]
            st.dataframe(pd.DataFrame([{"시각": time.strftime("%H:%M:%S", time.localtime(e["created_at"])),
                                        "단계": e["step"] or "", "종류": e["kind"], "내용": (e["message"] or "")[:200]}
                                       for e in ev]), hide_index=True, width="stretch")


def action_plan(store, run_id: str) -> None:
    """승인 ② 뒤 확정된 액션플랜. 내려받기는 실명 복원 규칙(거래처는 상호, 개인 고객은 동의 고객만)대로."""
    plan = store.get(run_id, "action_plan")
    if not plan:
        return
    with theme.card("pg-plan"):
        st.markdown("**액션플랜 (승인 ② 뒤 확정)**")
        rec = plan.get("recipients") or {}
        from axagent.textko import who

        st.caption(f"승인 {who(plan.get('approved_by', ''))} · 개인 고객 발송 대상 {len(rec.get('agreed') or [])}명 (세그먼트 "
                   f"{rec.get('segment_total', 0)}명 중 동의 안 함 {len(rec.get('refused') or [])}명, 동의 정보 없음 "
                   f"{len(rec.get('unknown') or [])}명 뺌). 거래처는 수신 동의 규칙을 적용하지 않습니다.")
        rows, text = data.action_plan_export(store, run_id)
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.download_button("액션플랜 내려받기 (CSV)", text.encode("utf-8-sig"), file_name=f"{run_id}_액션플랜.csv",
                           mime="text/csv", key=f"plan_dl:{run_id}")
        send, control = plan.get("send_list") or [], plan.get("control_list") or []
        if send or control:
            st.caption(f"개인 고객 발송 목록 {len(send)}건, 대조군 {len(control)}건. 회사 고객 ID만 넣고 이름과 전화번호는 넣지 "
                       "않습니다. 실제 발송은 회사 발송 시스템이 ID로 합니다. 대조군은 이번 달 보내지 않고 다음 회차에 비교합니다.")
            c1, c2 = st.columns(2)
            c1.download_button("발송 목록 (회사 고객 ID)", data.send_list_csv(send).encode("utf-8-sig"),
                               file_name=f"{run_id}_발송목록.csv", mime="text/csv", key=f"send_dl:{run_id}")
            c2.download_button("대조군 목록 (보내지 않음)", data.send_list_csv(control).encode("utf-8-sig"),
                               file_name=f"{run_id}_대조군.csv", mime="text/csv", key=f"ctl_dl:{run_id}")
            for n in plan.get("send_notes") or []:
                st.warning(n)
        for r in plan.get("rework_log") or []:
            st.caption(f"반려 기록: {r['target']} {r['action']} {r.get('action_name', '')} · {r['by']} · {r['reason']} → "
                       f"{r['result']}")


def _won(v) -> str:
    return "계산 불가" if v is None else f"{v:,.0f}"


def prescriptions(store, run_id: str) -> None:
    """처방 조합(M9) 결과. 읽기 전용. 고객에게 나가는 일은 승인 ②(M16)에서 정한다."""
    rx = store.get(run_id, "prescriptions") or []
    if not rx:
        return
    with theme.card("pg-rx"):
        log = store.get(run_id, "rx_log") or {}
        rv = data.revealer(store, run_id)
        lim = (log.get("limits") or {}).get("AI") or {}
        st.markdown("**처방 조합 (읽기 전용)**")
        st.caption(f"영업 방문 {lim.get('visits_used', 0)}/{lim.get('visits_cap', 0)}회 · 개인 발송 "
                   f"{lim.get('sends_used', 0):,}/{lim.get('sends_cap', 0):,}건. 비용 대비 기대 효과가 큰 순서로 한도 안에서 "
                   "골랐습니다. 기대 효과는 가정값으로 센 범위입니다. 고객에게 나가는 일은 승인 ②에서 사람이 정합니다.")
        for line in log.get("limit_basis") or []:
            st.caption(line.replace("~", "\\~"))        # 범위의 ~가 마크다운 취소선으로 읽히지 않게
        if log.get("demo_assumptions"):
            st.warning("시연용 가정: " + "; ".join(log["demo_assumptions"]).replace("~", "\\~") + ". 회사 자료나 본래 가정값이 아니라 "
                       "화면 시연을 위해 바꾼 값입니다.")
        if log.get("partial"):
            st.warning(f"비용 상한으로 일부만 처리됨. AI 고르기를 못 끝낸 대상: {', '.join(log.get('needs_check') or [])}")
        # 효과를 계산할 수 없는 액션은 계산 가능한 액션 뒤에 둔다
        rx = sorted(rx, key=lambda p: (p["numbers"]["effect_mid"] is None, p["target"], p["action_id"]))
        st.dataframe(pd.DataFrame([{
            "대상": rv.customer(p["target"], p.get("customer_type")) if p["kind"] == "거래처" else p["target"],
            "액션": f"{p['action_id']} {p['action_name']}", "상태": p["status"], "실행 방식": p["channel"],
            "담당": p["owner"], "기한": p["numbers"]["due"], "비용(원)": _won(p["numbers"]["cost"]),
            "기대 효과(원/월)": (f"{_won(p['numbers']['effect_lo'])} ~ {_won(p['numbers']['effect_hi'])}"
                              if p["numbers"]["effect_mid"] is not None else "효과 계산 불가"),
            "효과 계산": p["numbers"]["effect_basis"], "가정": " / ".join(p["numbers"]["assumptions"]),
            "확신": p.get("confidence") or "", "사례": f"{p['cases']['n']}건(성공 {p['cases']['success']})",
            "판단": f"{p.get('proposed_by', '')} 제안", "이유": rv.text(p.get("reason") or ""),
            "메모": " / ".join(p.get("notes") or [])} for p in rx]), hide_index=True, width="stretch")
        totals = log.get("totals") or {}
        if totals:
            with st.expander("비교용 추천 (규칙 기반, 무작위). 평가(D5)에서 씁니다"):
                st.dataframe(pd.DataFrame([{
                    "추천": k, "고른 처방": v["selected"], "한도 초과 보류": v["held"], "막힘": v.get("blocked", 0),
                    "비용 합계(원)": _won(v["cost"]),
                    "기대 효과 합계(원/월)": f"{_won(v['effect_lo'])} ~ {_won(v['effect_hi'])}"}
                    for k, v in totals.items()]), hide_index=True, width="stretch")
                st.caption("기대 효과 합계는 대상마다 가장 큰 액션 하나만 셉니다(같은 대상의 두 액션을 더하면 겹침).")


def cards(store, run_id: str) -> None:
    """처방 카드(M10). 목록 두 개(B2B, B2C), 목록마다 공식 하나."""
    rows = store.get(run_id, "rx_cards") or []
    if not rows:
        return
    with theme.card("pg-cards"):
        log = store.get(run_id, "card_log") or {}
        rv = data.revealer(store, run_id)
        st.markdown("**처방 카드**")
        st.caption(f"문체 다시 쓰기 {len(log.get('rewritten') or [])}장, 문체 확인 필요 {len(log.get('needs_check') or [])}장. "
                   "코드가 쓴 줄과 근거 원문은 문체 검사에서 뺍니다.")
        rlog = store.get(run_id, "review_log") or {}
        if rlog.get("status"):
            s = rlog["status"]
            st.caption(f"검토 에이전트: 통과 {s.get('통과', 0)}장, 반려 후 수정해 통과 {s.get('반려 후 수정해 통과', 0)}장, "
                       f"확인 필요 {s.get('확인 필요', 0)}장. 반려하면 사유와 근거 ID를 붙여 처방 조합이나 카드 글로 한 번 되돌립니다."
                       + (f" 검토 모델이 실패해 대체 모델로 검토한 묶음 {len(rlog['fallbacks'])}개." if rlog.get("fallbacks") else ""))
            if rlog.get("not_reviewed"):
                st.error(f"검토 안 됨 {len(rlog['not_reviewed'])}장 ({', '.join(rlog['not_reviewed'])}). 검토 에이전트 답이 없어 "
                         "다시 물었지만 없었습니다. 통과로 보지 않고 '확인 필요'로 남겼습니다.")
        revised = [c for c in rows if (c.get("review") or {}).get("before")]
        for c in revised:
            review_scene(c, rv)
        from axagent.decide import interview as iv

        sessions = iv.load_sessions(store, run_id)
        for key, name in (("B2B", "B2B 목록 (영업 방문 한도)"), ("B2C", "B2C 목록 (개인 발송 한도)")):
            mine = sorted([c for c in rows if c["list_key"] == key], key=lambda c: (c["rank"], c["target"]))
            if not mine:
                continue
            st.markdown(f"{name} · {mine[0]['formula']}")
            for c in mine:
                label = rv.customer(c["target"], c.get("customer_type")) if c["kind"] == "거래처" else c["target"]
                status = (c.get("style") or {}).get("status", "")
                rstatus = (c.get("review") or {}).get("status", "")
                tags = " · ".join(x for x in (status, f"검토 {rstatus}" if rstatus else "") if x)
                with st.expander(f"{c['rank']}위 {label} · {c['score_text']}" + (f" · {tags}" if tags else "")):
                    if rstatus == "확인 필요" and not (c.get("review") or {}).get("not_reviewed"):
                        # 검토가 끝까지 반려한 카드: 저장된 checks 글(예전 문구)이 아니라 검토 기록에서 바로 만든다
                        other = [x for x in c.get("checks") or [] if "검토 에이전트가 수정 뒤에도 반려" not in x
                                 and "번 반려해 사람이 확인해야 함" not in x]
                        st.warning("; ".join([rejected_text(c["review"], rv.text)] + other))
                    elif status == "문체 확인 필요" or rstatus == "확인 필요" or "규칙 대체" in status:
                        st.warning("; ".join(c.get("checks") or []))
                    st.text(rv.text(drop_evidence_ids(c["text"])))
                    for f in c.get("facts") or []:
                        st.caption(f"근거 숫자(가설 문항 답) · {rv.text(f)}")
                    if c.get("evidence"):
                        st.caption("근거 원문(문체 검사 안 함)")
                        for e in c["evidence"]:
                            st.caption(f"{e.get('id')} · {e.get('source')} · {rv.text(e.get('text') or '')}")
                    for d in iv.demo_evidence(sessions, c["target"]):        # D2: 시연 근거는 카드에만, 확정 근거와 평가에서 뺌
                        st.info(f"시연 근거 (확정 근거와 평가에서 뺌) · 인터뷰 {d['sid']} · {d['code']} '{rv.text(d['quote'])}'"
                                + (f" · {rv.text(d['detail'])}" if d["detail"] else ""))


def review_scene(c: dict, rv) -> None:
    """반려된 카드. 반려 사유, 문제 문장, 수정 전 카드와 수정 후 카드를 나란히 (시연 핵심 장면)."""
    r = c["review"]
    label = rv.customer(c["target"], c.get("customer_type")) if c["kind"] == "거래처" else c["target"]
    first = (r.get("rounds") or [{}])[0]
    st.markdown(f"**검토 에이전트가 반려한 카드 · {label} · {r['status']}**")
    if r.get("reviewer"):
        st.caption(f"검토 모델 {r['reviewer']}" + (f" ({r['fallback']})" if r.get("fallback") else "")
                   + ". 카드 글을 쓴 모델과 다른 모델이 검토합니다.")
    for i in first.get("issues") or []:
        st.error(f"반려 사유: {i['kind']}" + (f" (액션 {i['action_id']})" if i.get("action_id") else "")
                 + f"\n\n문제 문장: '{rv.text(i['sentence'])}'"
                 + (f"\n\n근거 ID: {', '.join(i['evidence_ids'])}" if i.get("evidence_ids") else "")
                 + (f"\n\n{i['note']}" if i.get("note") else ""))
    st.caption(f"되돌린 곳: {r.get('route', '')}. 수정 전 액션 {', '.join(r.get('before_actions') or [])} → "
               f"수정 후 액션 {', '.join(r.get('after_actions') or [])}")
    left, right = st.columns(2)
    with left:
        st.markdown("수정 전 카드")
        st.text(rv.text(drop_evidence_ids(r["before"])))
    with right:
        st.markdown("수정 후 카드")
        st.text(rv.text(drop_evidence_ids(r["after"])))
    if r["status"] == "확인 필요":
        last = (r.get("rounds") or [{}])[-1]
        st.warning(rejected_text(r, rv.text) + ".")


def new_run(store) -> None:
    with theme.card("pg-new"), st.expander("새 실행 시작 (파일 올리기)"):
        files = st.file_uploader("설문, 주문, 기기 기록, 영업 메모, 고객 정보 파일", accept_multiple_files=True,
                                 type=["csv", "xlsx", "xls", "hwp", "hwpx", "txt"], key="upload")
        llm_mapping = st.checkbox("AI 매핑 제안 쓰기", value=True, key="up_llm_map")
        demo = st.checkbox("시연용 가상 LLM으로 돌리기 (API 호출 없음)", value=False, key="up_demo")
        st.caption("올린 파일은 이 컴퓨터의 data/uploads 아래에만 저장합니다.")
        if st.button("실행 시작", disabled=not files, key="start_run"):
            rid = data.start_run(store, [(f.name, f.getvalue()) for f in files],
                                 llm_mapping=llm_mapping and not demo, demo_llm=demo)
            st.session_state["flash"] = f"새 실행 {rid}을(를) 시작했습니다."
            st.rerun()


def nav_pages() -> dict:
    from axagent.ui import nav

    return nav.PAGES


def agents_card(store, run_id: str) -> None:
    """31부: 에이전트별 요약(대상 수, 도구 호출 수, 결정 분포, 코드가 바꾼 결정 수). 갱신·기획 연결 실행도 함께."""
    import pandas as pd

    from axagent.track.update import update_runs_for
    from axagent.ui import agent_trace

    rows = agent_trace.agent_summary(store, run_id)
    for rid in update_runs_for(store, run_id):
        rows += [{**r, "에이전트": f"{r['에이전트']} · {data.run_label(rid)}"} for r in agent_trace.agent_summary(store, rid)]
    if not rows:
        return
    with theme.card("pg-agents"):
        theme.card_title("에이전트별 요약", "대상, 도구 호출, 결정 분포, 코드가 바꾼 결정. 거래처별 기록은 고객 상세 '에이전트 기록'")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
