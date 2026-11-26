"""③ 고객 응답 화면, 조사 모드 경로 (설계 A-5). `axagent respond` 앱에서 ?s=<조사>&v=<버전>&c=<접점>&k=<열쇠>[&m=tablet].

- 첫 화면에 소요 시간, 익명, 14세 이상 안내. 이름과 연락처는 묻지 않음. 회사명과 로고 없음.
- 한 화면 한 문항, 큰 버튼, 진행 막대. 2번을 지나면 1, 2번으로 돌아가기 막음. 이때부터 회사명 표시.
- 주관식 입력칸에 예시 문구 없음. 브랜드 보기는 순서 섞기, 기타와 해당 없음은 끝에 고정.
- 숨은 꼬리표: 사업, 상품, 접점, 노출 여부, 시점, 질문 버전, 응답 경로. 제출하면 바로 저장.
- 태블릿 행사장 모드는 제출 뒤 첫 화면으로 자동 복귀.
"""

from __future__ import annotations

import random
import time
import uuid
from datetime import date

import streamlit as st

from axagent.study import assets as A
from axagent.study import survey as S
from axagent.study.store import StudyStore

BACK_LOCK = ("Q1", "Q1B")   # 최초 상기를 지나 브랜드 이름이 보인 뒤에는 그 앞으로 돌아가지 않음


def _fail(msg: str = "열 수 없는 주소입니다. 받은 링크나 QR을 다시 확인해 주세요.") -> None:
    st.error(msg)
    st.stop()


def options_for(q: dict, key: str) -> list[str]:
    opts = list(q.get("options") or [])
    if not q.get("shuffle"):
        return opts
    head = [o for o in opts if o not in A.PINNED]
    tail = [o for o in opts if o in A.PINNED]
    random.Random(f"{key}|{q['qid']}").shuffle(head)
    return head + tail


MAX_Q, STEP_CAP = 17, 0.12


def progress_value(s: dict, seq: list[dict], answers: dict) -> float:
    """진행 막대(C-추가25 0-17): 답한 문항 수 ÷ (답한 문항 수 + 지금 경로에서 남은 문항 수). 보이는 값은 직전 값과 계산 값 중 큰 쪽
    (갈림길로 남은 문항이 늘어도, '이전'을 눌러도 줄지 않음). 마지막 문항 전까지 95%를 넘지 않고, 제출하면 100%."""
    remaining = sum(1 for q in seq if q["qid"] not in answers and not q.get("same_screen"))
    done = sum(1 for q in seq if q["qid"] in answers and not q.get("same_screen"))
    # C-추가27 U-6: 분모는 답한 수 + 지금 위치에서 남은 가장 긴 경로(한 사람 최대 MAX_Q문항). 첫 두 문항 뒤 약 12%
    calc = done / max(1, done + remaining, MAX_Q)
    prev = float(s.get("prog", 0.0))
    shown = min(0.95, prev + STEP_CAP, max(prev, calc))     # 갈림길로 짧아져도 한 걸음에 12%p까지, 남은 차이는 다음 문항들에
    shown = max(prev, shown)
    s["prog"] = shown
    return shown


def build_response(st_: dict, version: dict, channel: str, answers: dict, *, resp_id: str, started: float, now: float,
                   device: str, tablet: bool, stage: str | None = None) -> dict:
    cfg = st_["config"]
    qs = version["questions"]
    ch = next((c for c in cfg.get("channels") or [] if c["name"] == channel), {"exposed": True})
    path = [q for q in S.full_path(qs, answers, resp_id, cfg.get("seed", S.DEFAULT_SEED)) if q in answers]
    day = date.fromtimestamp(now).isoformat()
    return {"resp_id": resp_id, "version": version["version"], "channel": channel, "exposed": bool(ch.get("exposed")),
            "tablet": tablet, "business": cfg["business"], "product": cfg["product"], "date": day,
            "stage": stage or S.stage_of(day, cfg), "week": S.week_of(day, cfg), "answers": answers, "path": path,
            "branch": S.branch_of(qs, answers, resp_id, cfg.get("seed", S.DEFAULT_SEED)),
            "expected_seconds": S.path_seconds(qs, path), "seconds": round(now - started, 1), "submitted_at": now,
            "started_at": started, "device": "" if tablet else device, "virtual": False}


def page(ss: StudyStore, qp) -> None:
    sid, ver, ch, key = qp.get("s"), qp.get("v"), qp.get("c"), qp.get("k")
    tablet = qp.get("m") == "tablet"
    st_ = ss.get(sid) if sid else None
    if not st_ or not ver:
        _fail()
    v = ss.version(sid, int(ver))
    if not v or not v.get("access") or v["access"]["keys"].get(ch) != key:
        _fail()
    pk = A.pack(st_["config"]["business"])
    qs = v["questions"]
    sk = f"sr:{sid}:{ver}:{ch}"
    s = st.session_state.setdefault(sk, {})
    st.session_state.setdefault("device", uuid.uuid4().hex[:10])
    if s.get("done"):
        st.progress(1.0)                            # 제출하면 100%
        st.success("응답해 주셔서 감사합니다.")
        if tablet:
            st.caption("잠시 뒤 첫 화면으로 돌아갑니다")
            time.sleep(3)
            st.session_state[sk] = {}
            st.rerun()
        st.stop()
    if s.get("ended"):
        st.info("참여해 주셔서 감사합니다. 이 설문은 14세 이상만 답할 수 있어요.")
        if tablet:
            time.sleep(3)
            st.session_state[sk] = {}
            st.rerun()
        st.stop()
    if not s.get("started"):
        st.title("연말 사진 설문")
        st.write(pk.get("intro", ""))
        if tablet:
            st.caption("행사장 태블릿")
        if st.button("시작", type="primary", use_container_width=True):
            s.update({"started": time.time(), "answers": {}, "rid": "R" + uuid.uuid4().hex[:8], "hist": []})
            st.rerun()
        st.stop()
    answers = s["answers"]
    seq = S.sequence(qs, answers, s["rid"], st_["config"].get("seed", S.DEFAULT_SEED))
    cur = next((q for q in seq if q["qid"] not in answers), None)
    if cur is None or any(S.terminated(q, answers) for q in seq):
        ended = any(S.terminated(q, answers) for q in seq)
        r = build_response(st_, v, ch, answers, resp_id=s["rid"], started=s["started"], now=time.time(),
                           device=st.session_state["device"], tablet=tablet, stage=qp.get("stage"))
        ss.add_response(sid, r)
        s["ended" if ended else "done"] = True
        st.rerun()
    pre = [q["qid"] for q in seq if q.get("before_brand")]
    past_brand = bool(answers) and cur is not None and not cur.get("before_brand") and all(x in answers for x in pre)
    if past_brand:
        st.caption(pk.get("company_name", ""))
    st.progress(progress_value(s, seq, answers))
    st.markdown(f"### {cur['text']}")
    if cur.get("statement"):                       # 동의 문항: 질문 아래 줄에 문장을 굵게, 따옴표 없이(C-추가25 0-18)
        st.markdown(f"**{cur['statement']}**")
    hist = s["hist"]
    can_back = bool(hist) and not (past_brand and hist[-1] in BACK_LOCK)
    opts = options_for(cur, s["rid"])
    pair = next((q for q in seq if q.get("same_screen") == cur["qid"] and q["qid"] not in answers), None)
    if pair is not None:                                 # 최초 상기와 그 밖에 떠오르는 브랜드를 한 화면에(1번과 1B번)
        val = st.text_input("가장 먼저 떠오르는 브랜드", key=f"{sk}:{cur['qid']}", max_chars=100)
        st.markdown(f"**{pair['text']}**")
        val2 = st.text_area(" ", key=f"{sk}:{pair['qid']}", label_visibility="collapsed", max_chars=300)
        if st.button("다음", type="primary", use_container_width=True, key=f"{sk}:n:{cur['qid']}"):
            answers[cur["qid"]] = val.strip()
            answers[pair["qid"]] = val2.strip()
            hist.append(cur["qid"])
            st.rerun()
    elif cur["qtype"] == "짧은 주관식" or not opts:
        val = st.text_area(" ", key=f"{sk}:{cur['qid']}", label_visibility="collapsed", max_chars=300)
        go = st.button("다음", type="primary", use_container_width=True, key=f"{sk}:n:{cur['qid']}")
        if go:
            answers[cur["qid"]] = val.strip()
            hist.append(cur["qid"])
            st.rerun()
    elif cur["qtype"] == "모두 고르기":
        mx = cur.get("max_pick")
        st.caption(f"{mx}개까지 골라 주세요" if mx else "해당하는 것을 모두 골라 주세요")
        chosen = [o for j, o in enumerate(opts) if st.checkbox(o, key=f"{sk}:{cur['qid']}:{j}")]
        ex = [o for o in chosen if o in (cur.get("exclusive") or [])]
        bad = (mx and len(chosen) > mx) or (ex and len(chosen) > 1)
        if bad:
            st.warning(f"{mx}개까지 고를 수 있어요" if mx and len(chosen) > mx else f"'{ex[0]}'은 다른 보기와 함께 고를 수 없어요")
        if st.button("다음", type="primary", use_container_width=True, disabled=bool(bad) or not chosen, key=f"{sk}:n:{cur['qid']}"):
            answers[cur["qid"]] = [o for o in cur["options"] if o in chosen]
            hist.append(cur["qid"])
            st.rerun()
    else:
        scale = cur["qtype"] == "척도"
        row = st.container(horizontal=True, gap="small") if scale else st.container()   # 폰 폭 390px에서도 다섯 버튼이 한 줄
        for j, o in enumerate(opts):
            shown = (o.split(" ")[0] if o[:1].isdigit() else str(j + 1)) if scale else o      # 척도 버튼에는 숫자만
            if row.button(shown, width="stretch", key=f"{sk}:{cur['qid']}:{j}"):
                answers[cur["qid"]] = o.split(" ")[0] if scale and o[:1].isdigit() else o   # 저장되는 보기 값은 그대로
                hist.append(cur["qid"])
                st.rerun()
        if scale:
            ends = cur.get("scale_ends") or [opts[0].split(" ", 1)[-1], opts[-1].split(" ", 1)[-1]]
            st.markdown(f"<div style='display:flex;justify-content:space-between;font-size:14px;color:#5E646C'><span>{ends[0]}</span>"
                        f"<span>{ends[-1]}</span></div>", unsafe_allow_html=True)
    if can_back and st.button("이전", key=f"{sk}:back:{cur['qid']}"):
        last = hist.pop()
        answers.pop(last, None)
        for q in qs:
            if q.get("same_screen") == last:
                answers.pop(q["qid"], None)
        st.rerun()
