"""실행 재생 (B10). 저장된 실행을 단계별로 다시 보인다(모델을 부르지 않음, 네트워크가 끊겨도 됨).
시연 실행에서는 '시간 앞당기기'로 회차 마감 뒤(다음 회차 응답 도착, 인터뷰 마감, 무응답 처리)를 가상 결과로 보인다."""

from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from axagent.decide.followup import VIRTUAL
from axagent.ui import data, shell

SKIP = {"started"}


PIPELINE_KO = {"survey": "설문 실행"}


def step_titles(store, run_id: str) -> dict[str, str]:
    """단계 코드(cause_coding 등) → 화면 이름(파이프라인 단계 설명, 21부)."""
    pipe = data.pipeline_of(store.get_run(run_id))
    return {s.name: s.description or s.name for s in (pipe.steps if pipe else [])}


def event_text(e: dict) -> str:
    """사건 한 줄. 21부: 'created · pipeline=survey' 같은 영어 내부 값 대신 '만든 시각 13:20 · 설문 실행'."""
    if e["종류"] == "created":
        pipe = (e["내용"] or "").removeprefix("pipeline=").strip()
        return f"만든 시각 {e['시각'][:5]} · {PIPELINE_KO.get(pipe, '실행')}"
    from axagent.textko import plain_events

    return f"{e['시각']} · {KIND_KO.get(e['종류'], e['종류'])} · {plain_events(e['내용'])}"


def steps_of(store, run_id: str) -> list[dict]:
    """사건 기록을 단계별로 묶는다. 단계마다 기록 글, 승인과 반려, 고친 것, 비용."""
    usage = {u["task"]: u for u in data.usage_by_step(store, run_id)}
    titles = step_titles(store, run_id)
    out: dict[str, dict] = {}
    for e in store.events(run_id):
        step = e["step"] or "실행"
        if e["kind"] in SKIP:
            continue
        s = out.setdefault(step, {"step": step, "title": "실행 시작" if step == "실행" else titles.get(step, step),
                                  "events": [], "cost": usage.get(step, {}).get("cost", 0.0),
                                  "calls": usage.get(step, {}).get("calls", 0)})
        s["events"].append({"시각": time.strftime("%H:%M:%S", time.localtime(e["created_at"])), "종류": e["kind"],
                            "내용": (e["message"] or "")[:400]})
    return list(out.values())


KIND_KO = {"log": "기록", "completed": "완료", "waiting_approval": "승인 대기", "approved": "승인", "rejected": "반려",
           "edited": "사람이 고침", "done": "끝", "failed": "실패", "resumed": "재개", "field_response": "현장 응답",
           "time_forward": "시간 앞당기기", "skipped": "건너뜀"}


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "실행 재생")
    st.caption("저장된 실행을 단계별로 다시 봅니다. 모델을 부르지 않으므로 네트워크가 끊겨도 같은 화면이 나옵니다.")
    if not run_id:
        st.info("저장된 실행이 없습니다.")
        return
    steps = steps_of(store, run_id)
    if not steps:
        st.info("기록이 없습니다.")
        return
    key = f"rp_i:{run_id}"
    i = min(st.session_state.get(key, 0), len(steps) - 1)
    c1, c2, c3, c4 = st.columns(4)
    if c1.button("처음", key="rp_first"):
        i = 0
    if c2.button("이전", key="rp_prev"):
        i = max(0, i - 1)
    if c3.button("다음", key="rp_next"):
        i = min(len(steps) - 1, i + 1)
    auto = c4.toggle("자동 재생", key="rp_auto")
    st.session_state[key] = i
    st.progress((i + 1) / len(steps), text=f"{i + 1}/{len(steps)} 단계")
    show_step(steps[i])
    if auto and i < len(steps) - 1:
        time.sleep(2)
        st.session_state[key] = i + 1
        st.rerun()
    run = store.get_run(run_id)
    if data.is_showcase_run(run):                  # 20부: 응답 캐시 재생 고정본에서도
        forward(store, run_id)


def show_step(s: dict) -> None:
    st.subheader(s.get("title") or s["step"])
    if s["calls"]:
        st.caption(f"모델 호출 {s['calls']:.0f}번 · 비용 ${s['cost']:.4f}")
    for e in s["events"]:
        text = event_text(e)
        if e["종류"] in ("approved", "rejected", "edited"):
            st.info(text)
        elif e["종류"] == "failed":
            st.error(text)
        else:
            st.write(text)


UNIT = {"거래처": "곳", "개인 고객": "명"}


def deadline_rows(tf: dict) -> list[list[tuple[str, str]]]:
    """다음 회차 응답 칸(줄마다 칸 이름과 값). 21부에 거래처와 개인 고객을 나눴고, 22부에 늦게 온 답과 끝내 무응답도 나눔
    (거래처 '곳'과 개인 고객 '명'을 한 숫자로 더하면 단위가 맞지 않음). 예전 기록(나누지 않음)은 한 줄."""
    dl = tf["deadline"]
    bg = dl.get("by_group") or {}
    if not bg:
        return [[("마감 전 응답", f"{len(dl['responded'])}/{tf['recipients']}곳"), ("다시 보냄", f"{len(dl['resent'])}곳"),
                 ("늦게 온 답", f"{len(dl['late'])}곳"), ("끝내 무응답", f"{len(dl['missing'])}곳")]]
    rows = []
    for label, g in bg.items():
        u = UNIT.get(label, "곳")
        rows.append([(f"마감 전 응답 · {label}", f"{len(g.get('responded') or [])}/{g.get('n', 0)}{u}"),
                     (f"늦게 온 답 · {label}", f"{len(g.get('late') or [])}{u}"),
                     (f"끝내 무응답 · {label}", f"{len(g.get('missing') or [])}{u}")])
    return rows


def forward(store, run_id: str) -> None:
    """시간 앞당기기 (시연 실행에서만). 모든 숫자와 그래프에 '가상 결과 예시'."""
    st.divider()
    st.subheader("시간 앞당기기 (시연)")
    st.warning(f"아래 숫자는 모두 {VIRTUAL}입니다. 실제 응답이나 실제 처방 효과가 아닙니다.")
    tf = store.get(run_id, "time_forward")
    if st.button("회차 마감으로 시간 앞당기기", key="rp_forward", disabled=not store.get(run_id, "action_plan")):
        try:
            tf = data.time_forward(store, run_id, st.session_state.get("user_name") or "담당자")
        except ValueError as e:
            st.error(str(e))
    if not store.get(run_id, "action_plan"):
        st.caption("승인 ② 뒤 액션플랜이 확정된 실행에서만 앞당길 수 있습니다.")
    if not tf:
        return
    dl = tf["deadline"]
    st.markdown(f"**1. 다음 회차 응답 도착** ({VIRTUAL})")
    bg = dl.get("by_group") or {}
    for row in deadline_rows(tf):
        for col, (label, value) in zip(st.columns(len(row)), row):
            col.metric(f"{label} ({VIRTUAL})", value)
    st.markdown(f"**2. 인터뷰 마감** ({VIRTUAL})")
    if tf["interviews"]:
        st.dataframe(pd.DataFrame([{k: v for k, v in x.items() if k != "missing"} for x in tf["interviews"]]),
                     hide_index=True, width="stretch")
    else:
        st.caption("마감 때 답을 기다리던 인터뷰가 없습니다.")
    st.markdown(f"**3. 무응답 처리: 다시 보내기 1회 뒤에도 답이 없는 거래처의 다음 회차 신호** ({VIRTUAL})")
    if tf["signals"]:
        st.dataframe(pd.DataFrame([{("거래처" if k == "code" else k): v for k, v in {**x, "꼬리표": VIRTUAL}.items()}
                                   for x in tf["signals"]]), hide_index=True, width="stretch")      # 21부: 'code' 칸 이름
    else:
        st.caption("끝내 무응답인 거래처가 없습니다.")
    if bg:
        parts = [f"{k}({g.get('n', 0)}) {g.get('rule', '')}" for k, g in bg.items()]
        resent = " · ".join(f"{k} {len(g.get('resent') or [])}{UNIT.get(k, '곳')}" for k, g in bg.items())
        st.caption("가정 · " + " · ".join(parts) + f". 다시 보냄 {resent}. 거래처는 영업 담당 방문과 QR로 받고, "
                   f"개인 고객은 문자 링크 응답이 적어 지금 응답률을 따릅니다({VIRTUAL}, 같은 자료면 같은 결과). "
                   "처방 결과는 '기대와 실제' 화면에서 봅니다.")
    else:
        st.caption(f"가정 · 마감 전 응답 {tf['basis']['first_rate']:.0%}, 다시 보낸 뒤 응답 {tf['basis']['resend_rate']:.0%} "
                   f"({VIRTUAL}의 씨앗 무작위). 처방 결과는 '기대와 실제' 화면에서 봅니다.")
