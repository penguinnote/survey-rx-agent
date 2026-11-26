"""근거 따라가기 (U2). 결정, 처방 카드, 인터뷰 원인 어느 것이든 근거 ID를 따라 원문 위치(파일, 행, 회차)와 가린 원문,
오케스트레이터가 조사에 쓴 도구와 그 인자, 돌려받은 근거까지 본다.

가린 값만 보인다: 근거 원문은 저장된 표에서 실행의 가림기(이름, 전화번호, 주소, 상호 사전)를 거쳐 다시 만든 근거 색인에서만
읽고, 도구 인자도 가린다. 상호는 표시 규칙대로 되돌린다. 원본 표를 화면에 띄우는 길은 두지 않는다.
"""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from axagent.decide.evidence import drop_evidence_ids
from axagent.ui import data, shell

_ID = re.compile(r"^(?P<kind>[RMODI]):(?P<file>[^#:]+)(?:#(?P<sheet>[^:]+))?:(?P<row>[^:]+)(?::(?P<q>.+))?$")
KIND = {"R": "설문 응답", "M": "영업 메모", "O": "주문", "D": "기기 기록", "I": "인터뷰"}


def locate(eid: str) -> dict:
    """근거 ID → 원문 위치. R:파일#시트:행:문항, M/O/D:파일#시트:행, I:대화#턴."""
    if eid.startswith("I:"):
        sid, _, turn = eid[2:].partition("#")
        return {"종류": "인터뷰", "파일": f"인터뷰 {sid}", "행": turn, "문항": ""}
    m = _ID.match(eid)
    if not m:
        return {"종류": "", "파일": eid, "행": "", "문항": ""}
    return {"종류": KIND.get(m["kind"], m["kind"]), "파일": m["file"] + (f" ({m['sheet']})" if m["sheet"] else ""),
            "행": m["row"], "문항": m["q"] or ""}


def lookup(store, run_id: str):
    """가린 근거 색인. 저장된 학습, 평가 표를 실행의 가림기로 다시 가려 만든다. 인터뷰 인용(가린 채 저장)도 넣는다."""
    from axagent.boundary.masker import Masker, Vocabulary
    from axagent.coding.cause import ChoiceBank
    from axagent.decide import interview as iv
    from axagent.decide.evidence import EvidenceIndex

    masker = Masker(Vocabulary.from_json(store.get(run_id, "vocabulary")))
    tables = ("responses", "sales_memos", "orders", "devices")
    idx = EvidenceIndex.build(train={t: store.get(run_id, f"train:{t}") or [] for t in tables},
                              eval={t: store.get(run_id, f"eval:{t}") or [] for t in tables},
                              customers=store.get(run_id, "table:customers") or [],
                              device_links=store.get(run_id, "table:device_links") or [], masker=masker,
                              bank=ChoiceBank(store.get(run_id, "table:question_bank") or []))
    for s in iv.load_sessions(store, run_id):
        idx.add_interviews([{"id": f"{s.sid}#{i}", "customer_code": s.account, "customer_type": s.customer_type,
                             "quote": masker.mask_text(c["quote"])} for i, c in enumerate(s.causes)])
    return idx, masker


def mask_args(args: dict, masker) -> dict:
    return {k: (masker.mask_text(v) if isinstance(v, str) else v) for k, v in (args or {}).items()}


def tool_calls(store, run_id: str, target: str) -> list[dict]:
    """그 대상을 조사할 때 오케스트레이터가 부른 도구. 인자에 그 대상 코드가 있거나 돌려받은 근거가 그 대상 것인 호출."""
    out = []
    for b in (store.get(run_id, "orchestrator_log") or {}).get("batches") or []:
        for c in b.get("tool_calls") or []:
            args = c.get("args") or {}
            if target in [str(v) for v in args.values()] or any(f":{target}" in str(i) for i in c.get("ids") or []):
                out.append(c)
    return out


def subjects(store, run_id: str) -> list[dict]:
    """따라갈 판단 목록: 오케스트레이터 결정, 처방 카드, 인터뷰 원인."""
    from axagent.decide import interview as iv

    out = [{"key": f"결정:{d['target']}", "label": f"결정 · {d['target']} · {d.get('action') or d.get('status')}",
            "target": d["target"], "ids": d.get("evidence_ids") or [], "reason": drop_evidence_ids(d.get("reason") or ""),
            "changes": d.get("changes") or [], "tools": d.get("tools") or []}
           for d in store.get(run_id, "orchestrator_decisions") or []]
    out += [{"key": f"카드:{c['target']}", "label": f"처방 카드 · {c['target']} · {c['list_key']} {c['rank']}위",
             "target": c["target"], "ids": [e.get("id") for e in c.get("evidence") or [] if e.get("id")],
             "reason": c.get("reason") or "", "changes": [], "tools": []} for c in store.get(run_id, "rx_cards") or []]
    out += [{"key": f"인터뷰:{s.sid}", "label": f"인터뷰 원인 · {s.account} · {', '.join(c['code'] for c in s.causes)}"
             + (" · 시연" if s.demo else ""), "target": s.account,
             "ids": [f"I:{s.sid}#{i}" for i in range(len(s.causes))], "reason": s.status, "changes": [], "tools": []}
            for s in iv.load_sessions(store, run_id) if s.causes]
    return out


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "근거 따라가기", screen="evidence")
    st.caption("결정, 처방 카드, 인터뷰 원인의 근거를 원문 위치와 가린 원문, 조사에 쓴 도구까지 따라갑니다. 가린 값만 보입니다.")
    if not run_id or not store.get(run_id, "orchestrator_decisions"):
        st.info("오케스트레이터 결정까지 간 실행이 없습니다." if not run_id else
                "이 실행은 아직 오케스트레이터 결정까지 가지 않았습니다. 위에서 다른 실행을 고르세요.")
        return
    qp = st.query_params
    subs = subjects(store, run_id)
    if not subs:
        st.info("따라갈 판단이 없습니다.")
        return
    keys = [s["key"] for s in subs]
    k0 = keys.index(qp["k"]) if qp.get("k") in keys else 0
    sub = st.selectbox("판단", subs, index=k0, format_func=lambda s: s["label"], key="ev_sub")
    rv = data.revealer(store, run_id)
    idx, masker = lookup(store, run_id)
    st.markdown(f"**{rv.text(sub['label'])}**")
    if sub["reason"]:
        st.write(rv.text(masker.mask_text(sub["reason"])))
    for ch in sub["changes"]:
        st.caption(f"코드가 바꾼 이유: {rv.text(masker.mask_text(ch))}")
    rows = []
    for eid in sub["ids"]:
        it = idx.get(eid)
        loc = locate(eid)
        rows.append({"근거 ID": eid, **loc, "기간": it.period if it else "", "고객": rv.customer(it.customer_code) if it and
                     it.customer_code else "", "근거 종류": (it.kind or it.source) if it else "",
                     "가린 원문": rv.text(it.text) if it else "(색인에 없음)"})
    st.markdown("**근거**")
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        st.caption("근거 ID가 없습니다.")
    calls = tool_calls(store, run_id, sub["target"]) if sub["key"].startswith("결정:") else []
    st.markdown("**조사에 쓴 도구**")
    if not calls:
        st.caption("이 판단에는 도구 호출이 없습니다(규칙 판단이나 코드 판단이면 도구를 쓰지 않습니다).")
    for c in calls:
        with st.expander(f"{c['tool']} · 묶음 {c.get('batch')}"):
            from axagent.textko import args_text

            st.caption("인자 · " + args_text(mask_args(c.get("args"), masker)))      # 21부: JSON 대신 '거래처 S-101'

            got = [{"근거 ID": i, "가린 원문": rv.text(idx.get(i).text) if idx.get(i) else "(색인에 없음)"}
                   for i in c.get("ids") or []]
            st.caption(f"돌려받은 근거 {len(got)}개")
            if got:
                st.dataframe(pd.DataFrame(got), hide_index=True, width="stretch")
