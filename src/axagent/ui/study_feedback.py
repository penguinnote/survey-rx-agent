"""주관식 묶기 시험 탭('확장' 메뉴). 정답을 먼저 정하고 쓴 가상 시험 세트(개발 120, 확인 120)로 규칙과 모델 묶기를 채점한다.

규칙 점수는 화면에서 바로 셈. 모델 점수는 `axagent feedback-eval`로 저장한 결과가 있을 때만(화면에서 실제 호출 0).
"""

from __future__ import annotations

import streamlit as st

from axagent.study import feedback as FB
from axagent.ui import study_common as U
from axagent.ui import theme

GRAY = "#A9A6A8"


def _sub(t: str) -> None:
    st.markdown(f"<div style='font-size:20px;font-weight:700;margin:18px 0 6px'>{theme.esc(t)}</div>", unsafe_allow_html=True)


def _rows_html(head: list[str], rows: list[list[str]]) -> None:
    th = "".join(f"<th style='text-align:left;white-space:nowrap;color:{GRAY};font-weight:500;padding:6px 10px;border-bottom:1px solid #3A3234'>{theme.esc(h)}</th>"
                 for h in head)
    tr = "".join("<tr>" + "".join(f"<td style='padding:7px 10px;border-bottom:1px solid #262122;vertical-align:top'>{theme.esc(c)}</td>" for c in r) + "</tr>"
                 for r in rows)
    U.html(f"<div style='overflow-x:auto'><table style='width:100%;border-collapse:collapse;font-size:16px'><tr>{th}</tr>{tr}</table></div>")


def _pct(x: float | None, d: int = 0) -> str:
    return "-" if x is None else f"{x * 100:.{d}f}%"


@st.cache_data(show_spinner=False)
def _rule(path: str) -> dict:
    return FB.run(None, FB.Path(path))


def _set_view(label: str, path, saved: dict | None) -> None:
    r = _rule(str(path))["rule"]
    m = (saved or {}).get("model")
    st.markdown(f"<div style='font-size:18px;border:1px dashed #5A5254;border-radius:12px;padding:10px 16px'>{U.tag('가상')} "
                f"{theme.esc(label)} · 실제 응답 정확도 아님</div>", unsafe_allow_html=True)
    tf = lambda s, t: s["by_type"].get(t, {"exact": 0, "n": 0})   # noqa: E731
    tiles = [("규칙 정확 일치", f"{r['exact_rate']:.1%}", f"{r['exact']}/{r['n']}"),
             ("모델 정확 일치", f"{m['exact_rate']:.1%}" if m else "없음", f"{m['exact']}/{m['n']}" if m else "모델 채점 결과 없음"),
             ("함정 유형 규칙", f"{tf(r, '함정')['exact']}/{tf(r, '함정')['n']}", "낱말은 같고 뜻이 다른 답"),
             ("묶음별 평균 κ", f"{r['kappa_mean']:.2f}" + (f" / {m['kappa_mean']:.2f}" if m else ""), "규칙" + (" / 모델" if m else ""))]
    st.markdown("<div style='display:flex;gap:14px;margin:14px 0'>" + "".join(
        f"<div style='flex:1;background:#171415;border:1px solid #2A2526;border-radius:12px;padding:12px 16px'><div style='font-size:16px;color:{GRAY}'>{a}</div>"
        f"<div style='font-size:30px;font-weight:800'>{b}</div><div style='font-size:16px;color:{GRAY}'>{c}</div></div>" for a, b, c in tiles) + "</div>",
                unsafe_allow_html=True)
    left, right = st.columns([1, 1.25], gap="large")
    with left:
        _sub("유형별 정확 일치")
        _rows_html(["유형", "답", "규칙"] + (["모델"] if m else []),
                   [[t, f"{v['n']}개", f"{v['exact']}개 {v['rate']:.0%}"] + ([f"{tf(m, t)['exact']}개"] if m else []) for t, v in r["by_type"].items()])
    with right:
        _sub("묶음별 정밀도 · 재현율 · κ (규칙)")
        _rows_html(["묶음", "정답", "정밀도", "재현율", "κ"],
                   [[f"{x['cid']} {x['name']}", f"{x['n_truth']}개", _pct(x["precision"]), _pct(x["recall"]), "-" if x["kappa"] is None else f"{x['kappa']:.2f}"]
                    for x in r["per_cluster"]])
    if saved and saved.get("model_note"):
        st.caption(saved["model_note"])


def render() -> None:
    st.markdown("<div style='font-size:28px;font-weight:800'>주관식 묶기 시험</div>", unsafe_allow_html=True)
    st.caption("행사 참가자 설문의 '좋았던 점과 아쉬운 점'을 묶음표로 묶는 방법을, 정답을 먼저 정하고 새로 쓴 가상 답으로 채점. 방법은 개발 세트로 고치고, 잠근 뒤 확인 세트를 한 번 채점")
    t = st.tabs(["확인 세트", "개발 세트", "묶음표"])
    with t[0]:
        _set_view(FB.CHECK_LABEL, FB.CHECK, FB.load(FB.CHECK_OUT))
    with t[1]:
        _set_view(FB.LABEL, FB.DEV, FB.load(FB.OUT))
    with t[2]:
        _rows_html(["측면", "묶음", "이름", "정의", "열쇠말"], [[c["aspect"], c["cid"], c["name"], c["define"], ", ".join(c["keywords"])] for c in FB.codebook()])
