"""현장 응답 화면 (11/20). `axagent respond`로 담당자 화면과 따로 연다. 설문만 보이고 다른 화면(승인함 등)은 없다.

- 현장: ?r=<실행>&f=<현장용 열쇠>. 담당자가 태블릿에서 거래처를 고르고 같은 질문을 진행한다(상호는 담당자 화면 규칙대로 보임).
- QR, 링크: ?r=<실행>&k=<고객 열쇠>&via=qr|link. 매장 사장이나 고객이 직접 답한다. 이름과 코드는 화면에 보이지 않는다.
- 조사 모드(본선 지시문 C): ?s=<조사>&v=<버전>&c=<접점>&k=<열쇠>[&m=tablet]. study_respond.py가 한 화면 한 문항으로 받는다.
열쇠가 맞지 않으면 아무것도 보이지 않는다.
"""

from __future__ import annotations

import time

import streamlit as st

from axagent.ingest import field
from axagent.ui import data

st.set_page_config(page_title="설문 응답", layout="centered")


def _fail(msg: str = "열 수 없는 주소입니다. 받은 링크나 QR을 다시 확인해 주세요.") -> None:
    st.error(msg)
    st.stop()


def _interview_llm(store, run_id: str):
    from axagent.config import Settings
    from axagent.llm import build_llm
    from axagent.llm.demo import DEMO, demo_provider

    run = store.get_run(run_id)
    return build_llm(Settings(), provider=demo_provider() if run["config"].get("llm_provider") == DEMO else None)


def interview_page(store, run_id: str, key: str, replay: bool) -> None:
    """인터뷰 대화. 사장이 링크나 QR로 직접 답하거나(링크), 담당자가 방문이나 전화로 같은 질문을 하며 받아 적는다(현장).
    실시간이 막히면 저장해 둔 대화를 한 턴씩 재생한다(?replay=1)."""
    from axagent.boundary.masker import Masker, Vocabulary
    from axagent.decide import interview as iv
    from axagent.refdata import K, load_refdata

    try:
        s = iv.find_session(store, run_id, key)
    except Exception:  # noqa: BLE001  없는 실행
        s = None
    if s is None:
        _fail()
    st.title("인스탁스 사업자 인터뷰" + (" (담당자 진행)" if s.route == iv.FIELD_ROUTE else ""))
    st.caption(("담당자가 사장님께 같은 질문을 하고 답을 받아 적습니다. " if s.route == iv.FIELD_ROUTE else
                "몇 가지만 여쭤볼게요. 이름이나 연락처는 묻지 않습니다. ")
               + ("[시연 대화: 근거와 평가에서 뺍니다]" if s.demo else ""))
    if replay:
        n = st.session_state.setdefault(f"replay:{s.sid}", 1)
        for t in s.turns[:n]:
            with st.chat_message("assistant" if t.role == iv.INTERVIEWER else "user"):
                st.write(t.text)
        st.caption(f"저장된 대화 재생 {min(n, len(s.turns))}/{len(s.turns)}턴")
        if n < len(s.turns) and st.button("다음", key="replay_next"):
            st.session_state[f"replay:{s.sid}"] = n + 1
            st.rerun()
        return
    ref = load_refdata(store.get_run(run_id)["config"].get("assets_dir"))
    max_q = ref.th.int(K.INTERVIEW_MAX_Q)
    masker = Masker(Vocabulary.from_json(store.get(run_id, "vocabulary")))
    ask = iv.make_ask(_interview_llm(store, run_id), run_id)
    if not s.turns:
        try:
            with st.spinner("첫 질문을 준비하는 중이에요…"):
                iv.advance(s, None, ask=ask, masker=masker, ref=ref, max_q=max_q)
        except Exception as e:  # noqa: BLE001
            st.error(f"실시간 대화가 막혔습니다({type(e).__name__}). 주소 끝에 &replay=1을 붙여 저장된 대화를 재생하세요.")
            st.stop()
        iv.save_session(store, s, by="interviewer")
    for t in s.turns:
        with st.chat_message("assistant" if t.role == iv.INTERVIEWER else "user"):
            st.write(t.text)
    if s.done:
        st.success({iv.CONFIRMED: "인터뷰가 끝났습니다.", iv.LIMIT: "인터뷰가 끝났습니다.",
                    iv.HANDOFF_STATUS: "담당자에게 바로 전달했습니다."}.get(s.status, "인터뷰가 끝났습니다."))
        return
    ans = st.chat_input("사장님 답을 받아 적으세요" if s.route == iv.FIELD_ROUTE else "답을 입력해 주세요")
    if ans:
        with st.chat_message("user"):                 # 보낸 답을 먼저 보이고, 기다리는 동안 무엇을 하는지 띄운다
            st.write(masker.mask_text(ans))
        try:
            with st.chat_message("assistant"), st.spinner("답을 읽고 다음 질문을 고르는 중이에요…"):
                iv.advance(s, ans, ask=ask, masker=masker, ref=ref, max_q=max_q)
        except Exception as e:  # noqa: BLE001
            st.error(f"실시간 대화가 막혔습니다({type(e).__name__}). 주소 끝에 &replay=1을 붙여 저장된 대화를 재생하세요.")
            st.stop()
        iv.save_session(store, s, by="interviewer")
        st.rerun()


def main() -> None:
    qp = st.query_params
    if qp.get("s"):
        from axagent.study.store import StudyStore
        from axagent.ui import study_respond

        study_respond.page(StudyStore(data.open_store(data.db_path())), qp)   # 조사 응답은 조사 DB(AX_SECTOR_DB가 있어도)
        return
    run_id, fkey, key = qp.get("r"), qp.get("f"), qp.get("k")
    if not run_id:
        _fail()
    store = data.open_store()
    if qp.get("i"):
        interview_page(store, run_id, qp.get("i"), replay=qp.get("replay") == "1")
        return
    try:
        access = store.get(run_id, "field_access")
    except Exception:  # noqa: BLE001  없는 실행
        access = None
    if not access:
        _fail()
    questions_all = store.get(run_id, "questionnaire") or []
    rnd = (store.get(run_id, "survey_export") or {}).get("round") or ""

    if fkey and fkey == access.get("field_key"):
        route = field.FIELD
        rv = data.revealer(store, run_id)
        accounts = sorted(((v["code"], v["type"]) for v in access["keys"].values() if v["type"] in field.ACCOUNT_TYPES))
        st.title("현장 설문 (담당자 진행)")
        st.caption("담당자가 거래처와 함께 같은 질문을 진행합니다. 답을 고른 뒤 제출하면 응답 표에 '현장'으로 저장됩니다.")
        if not accounts:
            _fail("현장에서 받을 거래처가 없습니다.")
        code, ctype = st.selectbox("거래처", accounts, format_func=lambda a: f"{rv.customer(a[0], a[1])} · {a[1]}",
                                   key="field_account")
        by = st.text_input("진행한 담당자", value=st.session_state.get("field_by", ""), key="field_by")
    elif key and key in access.get("keys", {}):
        route = field.VIA_ROUTE.get(qp.get("via") or "", field.LINK)
        code, ctype = access["keys"][key]["code"], access["keys"][key]["type"]
        by = route
        st.title("인스탁스 고객 설문")
        st.caption("몇 분이면 끝납니다. 답은 서비스 개선에만 씁니다. 이름이나 연락처는 묻지 않습니다.")
    else:
        _fail()

    qs = field.questions_for(ctype, questions_all)
    if not qs:
        _fail("지금 받을 설문이 없습니다.")
    started_key = f"started:{run_id}:{code}"
    st.session_state.setdefault(started_key, time.time())
    done_key = f"done:{run_id}:{code}:{route}"
    if st.session_state.get(done_key):
        st.success("응답해 주셔서 감사합니다.")
        if route == field.FIELD and st.button("다른 거래처 진행"):
            st.session_state.pop(done_key, None)
            st.session_state.pop(started_key, None)
            st.rerun()
        st.stop()

    answers: dict[str, str] = {}
    problems: dict[str, str] = {}
    orders = {q["qid"]: field.option_order(run_id, code, q) for q in qs}   # 원인 문항은 응답자마다 섞은 순서
    with st.form(f"survey:{code}:{route}"):
        for i, q in enumerate(qs, start=1):
            label = f"{i}. {q['text']}" + ("" if field.required(q) else " (선택)")
            opts = orders[q["qid"]]
            other = field.other_option(q)
            if q["qtype"] == "짧은 주관식" or not opts:
                answers[q["qid"]] = st.text_area(label, key=f"a:{q['qid']}", max_chars=300)
                continue
            if q["qtype"] == field.MULTI:
                st.markdown(f"**{label}** · 해당하는 것을 모두 골라 주세요")
                chosen = [o for j, o in enumerate(opts) if st.checkbox(o, key=f"a:{q['qid']}:{j}")]
            else:
                pick = st.radio(label, opts, index=None, horizontal=q["qtype"] == "척도", key=f"a:{q['qid']}")
                chosen = [] if pick is None else [pick]
            text = st.text_input("기타를 고르셨다면 적어 주세요", key=f"o:{q['qid']}", max_chars=100) if other else ""
            answers[q["qid"]], problems[q["qid"]] = field.compose(q, chosen, text)
        sent = st.form_submit_button("제출", type="primary")
    if sent:
        bad = [(i, problems[q["qid"]]) for i, q in enumerate(qs, 1) if problems.get(q["qid"])]
        if bad:
            st.warning(" · ".join(f"{i}번: {p}" for i, p in bad))
            st.stop()
        miss = field.missing(qs, answers)
        if miss:
            st.warning("답하지 않은 문항이 있습니다: " + ", ".join(str(next(i for i, q in enumerate(qs, 1) if q["qid"] == m))
                                                         + "번" for m in miss))
            st.stop()
        rows = field.build_rows(code, ctype, rnd, qs, answers, route, st.session_state[started_key], orders=orders)
        field.save(store, run_id, rows, by=(by or route).strip() or route)
        st.session_state[done_key] = True
        st.rerun()


main()
