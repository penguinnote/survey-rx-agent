"""변화 (11/22 밤 9부). 이어 붙이기 실행에서 기준 실행과 달라진 점: 항목별 목록과 세 줄 요약. 항목마다 거래처 상세나 돌파구로 간다.
숫자는 changes 단계(코드 계산)에서. 요약은 AI가 목록만 받아 쓰고, 목록 밖 숫자가 있으면 막혀 목록만 보인다.
19부: 실행 ID 대신 실행 이름(J, K)과 날짜, 원인은 코드와 이름을 함께, 거래처 상세는 버튼으로."""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from axagent.track import changes as tc
from axagent.track.append import chain
from axagent.ui import data, nav, shell, theme


def _pct(v) -> str:
    return "—" if v is None else f"{v * 100:+.0f}%"


def _cause_names(store, run_id: str) -> dict[str, str]:
    from axagent.refdata import load_refdata

    try:
        ref = load_refdata(store.get_run(run_id)["config"].get("assets_dir"))
        return {c.code_id: c.name for c in ref.cause_codes}
    except Exception:  # noqa: BLE001 — 이름을 못 읽어도 코드는 보인다
        return {}


def with_names(text: str, names: dict[str, str]) -> str:
    """'C09' → 'C09 활용 템플릿 부족'(이미 이름이 붙어 있으면 그대로)."""
    def one(m: re.Match) -> str:
        code, rest = m.group(1), text[m.end():]
        name = names.get(code)
        return code if not name or rest.lstrip().startswith(name) else f"{code} {name}"
    return re.sub(r"\b(C\d{2})\b", one, text or "")


def render() -> None:
    store = data.open_store()
    run_id = shell.header(store, "변화", "지난번과 달라진 점")
    if not run_id:
        st.info("아직 실행이 없습니다.")
        return
    from axagent.ui import news_ui

    news_ui.news_and_judgments(store, run_id)       # 31부: 이번 주 새 소식과 에이전트 판단(갱신 실행이 있을 때)
    ch = store.get(run_id, "changes")
    runs = chain(store, run_id)
    labels = data.run_labels()
    names = _cause_names(store, run_id)
    st.caption("실행 사슬: " + " → ".join(data.run_title(store, r, labels) for r in runs))
    if not ch:
        st.info("이 실행은 이어 붙이기 실행이 아니거나 아직 비교 단계 전입니다. `axagent append <기준 실행> <새 파일>`로 만듭니다.")
        return
    with theme.card("ch-summary"):
        theme.card_title("세 줄 요약", f"기준 {data.run_title(store, ch['base_run'], labels)}과 비교 · AI가 코드가 센 목록만 받아 씀")
        sm = ch.get("summary")
        if sm and sm.get("lines") and not sm.get("blocked"):
            for line in sm["lines"]:
                st.markdown(f"- {with_names(data.titled(store, line, labels), names)}")
        elif sm and sm.get("blocked"):
            st.caption(f"요약이 숫자 검사에서 막혀 목록만 보입니다({sm.get('why', '')}).")
        else:
            st.caption("요약 없음(가상 모드이거나 달라진 점이 없음). 아래 목록이 코드가 센 전부입니다.")
        st.caption(tc.one_line(ch))
    items = ch["items"]
    for key, label in tc.LABELS.items():
        rows = items.get(key) or []
        if not rows:
            continue
        with theme.card(f"ch-{key}"):
            theme.card_title(label, f"{len(rows)}건")
            if key in ("new_risky", "less_risky"):
                df = [{"거래처": r["code"], "유형": r.get("type") or "", "매출 지표": _pct(r.get("change")),
                       data.SIGNAL: data.stage_name(r.get("stage"))} for r in rows]
            elif key == "recovering":
                df = [{"거래처": r["code"], "전": _pct(r["before"]), "지금": _pct(r["after"]),
                       "기준": r.get("basis") or "기준 실행 대비"} for r in rows]
            elif key == "rx_response":
                df = [{"거래처": r["code"] + (" (세그먼트, 유형 주문 월평균)" if r.get("segment") else ""),
                       "처방": r.get("action") or "", "기대 효과(원)": r.get("expected_won"),
                       "전 매출 지표": _pct(r.get("before_change")), "지금 매출 지표": _pct(r.get("actual_change")),
                       **({"출처": r["source"], "실행": r.get("executed") or ""} if r.get("source") else {})} for r in rows]
            elif key == "new_causes":
                df = [{"원인": with_names(r["cause"], names), "글 수": r["texts"]} for r in rows]
            elif key == "rank_moves":
                df = [{"거래처": r["code"], "전 순위": r["before"], "지금 순위": r["after"],
                       "위험 백분위(전 → 지금, 0이 가장 위험)": (f"{r['before_pct']:.0f} → {r['after_pct']:.0f}"
                                                         if r.get("before_pct") is not None else ""),
                       "이유": r.get("why") or f"순위 {r['up']:+d}계단"} for r in rows]
            elif key in ("new_groups", "gone_groups"):
                df = [{"묶음": with_names(r["group"], names)} for r in rows]
            elif key == "new_market_cases":
                df = [{"묶음": r["group"], "출처": r["source"], "제목": r.get("title", "")[:60]} for r in rows]
            else:
                df = rows
            st.dataframe(pd.DataFrame(df[:50]), hide_index=True, width="stretch")
            if key in ("new_risky", "less_risky"):
                st.caption(f"위험 기준은 매출 지표 {-ch.get('drop', 0.1) * 100:.0f}% 이하. 설문 신호(신호 없음·주의·사각지대·끊김)는 "
                           "설문 응답으로 따로 셈. 매출이 떨어진 거래처도 설문 신호가 없으면 '신호 없음'.")
            if len(df) > 50:
                st.caption(f"위 50건만 보임 · 외 {len(df) - 50}건")
            codes = [r["code"] for r in rows if r.get("code") and not r.get("segment")][:6]
            if codes and "customer" in nav.PAGES:
                cols = st.columns(max(len(codes), 3))
                for c, code in zip(cols, codes):
                    c.page_link(nav.PAGES["customer"], label=f"거래처 상세 보기 · {code}", icon=":material/person:",
                                query_params={"run": run_id, "code": code})
            if key in ("new_groups", "new_market_cases") and "breakthrough" in nav.PAGES:
                st.page_link(nav.PAGES["breakthrough"], label="돌파구에서 보기", query_params={"run": run_id})
