"""머리 줄 (모든 화면 같은 모양, 11/21).

왼쪽에 큰 제목을 가는 글씨로("홈 / 이번 회차"), 가상 결과가 있는 실행이면 제목 옆에 "{기준 달} 이후는 가상 결과 예시".
오른쪽에 실행 선택과 역할 선택. 선택은 st.session_state의 run_id, user_role에 두어 화면을 옮겨도 유지된다
(위젯 키는 따로 두고 바꿀 때 옮겨 적는다. 화면을 옮기면 Streamlit이 그리지 않은 위젯 값을 지우기 때문).
다른 화면이 ?run=으로 실행을 정해 보내면 그 실행을 한 번 따른다.
처음 열면 `axagent ui --run`으로 정한 실행(AX_UI_RUN), 없으면 가장 최근에 끝난 실행, 끝난 실행이 없으면 가장 최근 실행을 고른다.
화면마다 맞는 실행이 따로 있어(fit.py) 고른 실행에 그 화면 자료가 모자라면 맨 위에 안내와 바꾸기 버튼을 띄운다.
사이드바에 있던 이름 입력, 안내 문구, 실행 기록 위치는 settings()(성과판 아래 '설정')로 옮겼다.
"""

from __future__ import annotations

from typing import Any, Callable

from axagent.ui import theme

ALL_ROLES = "전체 보기"
RUN, ROLE, NAME = "run_id", "user_role", "user_name"
GUIDE = "결정은 사람이 합니다. 화면의 AI 결과는 모두 제안입니다."
_BASE_MONTH: dict[tuple, str | None] = {}


SIDE_PIPELINES = ("update", "plan")            # 31부: 갱신·기획 연결 실행은 기준 실행 화면에 붙어 보이고 실행 고르기에는 없다


def run_ids(store: Any, limit: int = 50) -> list[str]:
    return [r["run_id"] for r in store.list_runs(limit) if r.get("pipeline") not in SIDE_PIPELINES]


def default_run(store: Any, options: list[str]) -> str | None:
    """처음 고를 실행: --run(AX_UI_RUN) > 가장 최근에 끝난 실행 > 가장 최근 실행."""
    import os

    want = (os.getenv("AX_UI_RUN") or "").strip()
    if want in options:
        return want
    done = next((r["run_id"] for r in store.list_runs(200) if r["status"] == "done" and r["run_id"] in options), None)
    return done or (options[0] if options else None)


def set_run(run_id: str) -> None:
    """안내의 바꾸기 버튼. 사람이 누를 때만 바뀐다."""
    import streamlit as st

    st.session_state[RUN] = run_id
    st.session_state["_qp_run"] = None
    if "run" in st.query_params:
        del st.query_params["run"]


def current_run(store: Any, options: list[str] | None = None) -> str | None:
    import streamlit as st

    options = run_ids(store) if options is None else options
    qp = st.query_params.get("run")
    if qp in options and st.session_state.get("_qp_run") != qp:      # 다른 화면에서 ?run=으로 보낸 실행은 한 번 따른다
        st.session_state["_qp_run"] = qp
        st.session_state[RUN] = qp
    cur = st.session_state.get(RUN)
    if cur not in options:
        cur = default_run(store, options)
        st.session_state[RUN] = cur
    return cur


def _picked_run() -> None:
    import streamlit as st

    st.session_state[RUN] = st.session_state["hdr_run"]
    st.session_state["_qp_run"] = None
    if "run" in st.query_params:                 # 주소의 ?run=이 고른 실행을 다시 덮지 않게
        del st.query_params["run"]


def _picked_role() -> None:
    import streamlit as st

    st.session_state[ROLE] = st.session_state["hdr_role"]


def user() -> str:
    import streamlit as st

    return (st.session_state.get(NAME) or "담당자").strip() or "담당자"


def role() -> str:
    import streamlit as st

    return st.session_state.get(ROLE) or ALL_ROLES


def base_month(store: Any, run_id: str) -> str | None:
    """시간 앞당기기의 기준 달(가상 결과가 시작되기 전 마지막 실제 달). 사업 효과 계산의 today."""
    tf = store.get(run_id, "time_forward")
    if not tf:
        return None
    key = (run_id, tf.get("at"), str(tf.get("seed")))
    if key not in _BASE_MONTH:
        from axagent.ui import data

        try:
            _BASE_MONTH[key] = data.impact(store, run_id)[0]["today"]
        except Exception:                        # 매출 자료가 없는 실행 등
            _BASE_MONTH[key] = None
    return _BASE_MONTH[key]


def virtual_note(store: Any, run_id: str | None) -> str | None:
    from axagent.decide.impact import VIRTUAL

    if not run_id or not store.get(run_id, "time_forward"):
        return None
    m = base_month(store, run_id)
    return f"{m} 이후는 {VIRTUAL}" if m else f"시간 앞당기기 뒤는 {VIRTUAL}"


def badge(text: str) -> str:
    c = theme.COLORS
    return (f'<span style="display:inline-block;background:{c["virtual_bg"]};color:{c["virtual_text"]};'
            f'font-size:0.82rem;font-weight:500;padding:3px 10px;border-radius:4px;white-space:nowrap">'
            f"{theme.esc(text)}</span>")


def header(store: Any, title: str, sub: str = "", *, runs: list[str] | None = None,
           below_right: Callable[[str | None], None] | None = None, show_run: bool = True,
           screen: str | None = None, below_left: Callable[[str | None], None] | None = None) -> str | None:
    """머리 줄을 그리고 고른 실행 ID를 돌려준다. below_right는 오른쪽 선택 칸 아래에 더 그릴 것(홈의 숫자 셋).
    screen을 주면 고른 실행이 그 화면에 맞는지 보고, 모자라면 안내와 바꾸기 버튼을 띄운다(fit.py)."""
    import streamlit as st

    from axagent.review.roles import ROLES

    options = run_ids(store) if runs is None else runs
    run_id = current_run(store, options) if show_run else None
    left, right = st.columns([6, 5], vertical_alignment="center")
    with left:
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.title(title + (f" / {sub}" if sub else ""), anchor=False, width="content")
            note = virtual_note(store, run_id)
            if note:
                theme.html(badge(note))
        if below_left is not None:            # 제목 아래(홈의 승인 대기)
            below_left(run_id)
    with right:
        c1, c2 = st.columns([3, 2])
        if show_run:
            if options:
                st.session_state["hdr_run"] = run_id
                from axagent.ui import data as _data
                labels = _data.run_labels()            # 19부: 시연 DB면 실행 이름(A~K)도
                c1.selectbox("실행", options, key="hdr_run", on_change=_picked_run, label_visibility="collapsed",
                             format_func=lambda r: f"실행 {labels[r]} · {r}" if r in labels else f"실행 {r}",
                             help="화면을 옮겨도 고른 실행이 유지됩니다")
            else:
                c1.caption("아직 실행이 없습니다")
        roles = [ALL_ROLES, *ROLES]
        st.session_state["hdr_role"] = role() if role() in roles else ALL_ROLES
        c2.selectbox("역할", roles, key="hdr_role", on_change=_picked_role, label_visibility="collapsed",
                     format_func=lambda r: f"역할 · {r}", help=GUIDE)
        if below_right is not None:
            below_right(run_id)
    if screen and show_run:
        from axagent.ui import fit

        fit.suggest(store, run_id, screen, options)
    return run_id


def settings(store_path: Any) -> None:
    """사이드바에 있던 것: 내 이름(승인 기록에 남음), 안내 문구, 실행 기록 위치. 성과판 아래 '설정'에 둔다."""
    import streamlit as st

    with st.expander("설정"):
        st.session_state["set_name"] = user()
        st.text_input("내 이름 (승인과 반려 기록에 남습니다)", key="set_name",
                      on_change=lambda: st.session_state.update({NAME: st.session_state["set_name"]}))
        st.caption(GUIDE)
        st.caption(f"실행 기록: {store_path}")
