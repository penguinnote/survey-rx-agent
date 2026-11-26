"""돌파구의 '기획안 올리기' (11/23 31부 C). 사람이 만든 '어떻게'(기획안)에 AI가 '어디에'를 붙인다."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd
import streamlit as st

from axagent.ui import data, theme


def plan_runs(store: Any, base: str) -> list[str]:
    out = []
    for r in store.list_runs(300):
        if r.get("pipeline") == "plan" and (store.get_run(r["run_id"]).get("config") or {}).get("base_run") == base:
            out.append(r["run_id"])
    return out


def _start(store: Any, base: str, plan: dict, plan_file: str | None) -> str:
    from axagent.pipelines import registry
    from axagent.state import Runner

    bcfg = store.get_run(base)["config"]
    cfg = {"base_run": base, "plan": plan, "plan_file": plan_file, "llm_provider": bcfg.get("llm_provider"),
           "real_generated": bcfg.get("real_generated"), "today": bcfg.get("today"), "assets_dir": bcfg.get("assets_dir")}
    rid = Runner(store, None, registry()).start("plan", {k: v for k, v in cfg.items() if v not in (None, {}, "")})
    data.start_worker(rid)
    return rid


def plan_card(store: Any, base: str) -> None:
    with theme.card("bt-plan"):
        theme.card_title("기획안 연결", "사람이 만든 기획안에 맞는 원인과 거래처 묶음을 붙임 · 승인하면 회사 액션 목록에 추가")
        with st.expander("기획안 올리기"):
            with st.form("plan_form", clear_on_submit=True, border=False):
                title = st.text_input("제목")
                content = st.text_area("내용", height=100)
                c1, c2, c3 = st.columns(3)
                target = c1.text_input("대상", placeholder="예: 기업과 제휴처(웨딩홀)")
                cost = c2.text_input("비용", placeholder="예: 키트당 30000원")
                period = c3.text_input("기간", placeholder="예: 3개월")
                up = st.file_uploader("또는 문서 파일(DOCX, PDF, TXT)", type=["docx", "pdf", "txt", "md", "hwpx"])
                if st.form_submit_button("올리고 연결하기") and (content.strip() or up is not None):
                    path = None
                    if up is not None:
                        d = data.ROOT / "data" / "uploads" / ("plan-" + time.strftime("%Y%m%d-%H%M%S"))
                        d.mkdir(parents=True, exist_ok=True)
                        path = str(d / up.name)
                        (d / up.name).write_bytes(up.getvalue())
                    rid = _start(store, base, {"title": title, "content": content, "target": target, "cost": cost,
                                               "period": period}, path)
                    st.success(f"기획 연결 실행 {rid}를 시작했습니다. 끝나면 아래와 승인함('액션 목록에 추가')에 보입니다.")
        rows = []
        for rid in plan_runs(store, base):
            run = store.get_run(rid)
            rec = (store.get(rid, "plan_links") or [{}])[0]
            dr = rec.get("draft") or {}
            saved = store.get(rid, "plan_saved") or {}
            rows.append({"기획안": rec.get("title") or (run["config"].get("plan") or {}).get("title", ""),
                         "맞는 원인": ", ".join(dr.get("cause_codes") or []),
                         "거래처": sum(g.get("n", 0) for g in rec.get("groups") or []),
                         "비슷한 기존 액션": ", ".join(dr.get("similar_actions") or []),
                         "상태": ("저장 " + saved["action_id"]) if saved else data.STATUS_KO.get(run["status"], run["status"]),
                         "정한 쪽": rec.get("by", "")})
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            last = plan_runs(store, base)[-1]
            rec = (store.get(last, "plan_links") or [{}])[0]
            if rec:
                with st.expander("최근 기획 연결 자세히(맞는 곳, 맞지 않는 곳, 에이전트 도구 기록)"):
                    for g in rec.get("groups") or []:
                        st.markdown(f"- {g['cause_code']} 거래처 {g['n']}곳 · 기대 효과 월 {g['effect'][0]:,}~{g['effect'][2]:,}원(코드)")
                    for mm in (rec.get("draft") or {}).get("mismatches") or []:
                        st.markdown(f"- 맞지 않음 · {theme.esc(mm['who'])}: {theme.esc(mm['why'])}")
                    for c in rec.get("changes") or []:
                        st.caption(f"코드 검사: {c}")
                    for c in rec.get("tools") or []:
                        st.caption(f"도구 · {c.get('tool')}({', '.join(f'{k} {v}' for k, v in (c.get('args') or {}).items() if v)}) → {c.get('found', '')}")
        else:
            st.caption("올린 기획안이 없습니다.")
