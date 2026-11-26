"""새 소식 화면 조각 (11/23 31부 B). 새 소식 남기기, 새 소식 확인, 에이전트가 만든 할 일과 알림, 홈 '이번 주 에이전트가 한 일'."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from axagent.track import news as nw
from axagent.track import update as up
from axagent.ui import data, theme


def news_form(store: Any, base: str, *, code: str | None = None, key: str = "news") -> None:
    """'새 소식 남기기': 종류 고르기와 한 줄 내용. 저장하면 갱신 대기열에 들어간다."""
    with st.form(f"form:{key}", clear_on_submit=True, border=True):
        st.markdown("**새 소식 남기기**")
        c1, c2 = st.columns([1, 3])
        kind = c1.selectbox("종류", nw.KINDS, key=f"{key}:kind")
        if code is None:
            codes = sorted({str(c.get("customer_code")) for c in store.get(base, "table:customers") or []})
            code_v = c2.selectbox("거래처", codes, key=f"{key}:code") if codes else c2.text_input("거래처 코드", key=f"{key}:code")
        else:
            code_v = code
            c2.caption(f"거래처 {code}")
        text = st.text_input("한 줄 내용", key=f"{key}:text", placeholder="예: 다음 달부터 주문을 줄이겠다고 함")
        if st.form_submit_button("남기기") and text.strip() and code_v:
            who = st.session_state.get("user_name") or st.session_state.get("user_role") or "담당자"
            up.enqueue(store, base, news=[{"customer_code": code_v, "date": _today(store, base), "kind": kind,
                                           "content": text.strip(), "author": who, "source": "화면"}], by=who)
            st.success("대기열에 넣었습니다. '새 소식 확인'을 누르면 에이전트가 판단합니다.")


def _today(store: Any, base: str) -> str:
    import datetime as dt

    return str(store.get_run(base)["config"].get("today") or dt.date.today().isoformat())[:10]


def check_button(store: Any, base: str, *, key: str = "check") -> None:
    """'새 소식 확인': 대기열과 감시 폴더를 한 번 처리한다(갱신 실행을 띄움)."""
    n = up.pending_count(store, base)
    running = [r for r in up.update_runs_for(store, base) if store.get_run(r)["status"] == "running"]
    c1, c2 = st.columns([1, 3])
    if c1.button(f"새 소식 확인 ({n}건 대기)", key=f"{key}:btn", disabled=bool(running) or n == 0, type="primary"):
        rid = _start(store, base)
        st.session_state["flash"] = f"갱신 실행 {rid}를 시작했습니다. 끝나면 할 일과 알림이 보입니다."
        st.rerun()
    if running:
        c2.caption("갱신 실행이 진행 중입니다. 잠시 뒤 새로 고치세요.")
    else:
        c2.caption("대기열(화면 입력)과 감시 폴더(data/watch/실행/news, memos, orders)를 한 번 처리합니다. 숫자는 코드가 다시 셉니다.")


def _watch_dir(base: str) -> str:
    return str(data.ROOT / "data" / "watch" / base)


def _start(store: Any, base: str) -> str:
    """갱신 실행을 만들고 작업자로 돌린다(화면은 기다리지 않음)."""
    from axagent.pipelines import registry
    from axagent.state import Runner

    bcfg = store.get_run(base)["config"]
    cfg = {"base_run": base, "assets_dir": bcfg.get("assets_dir"), "today": bcfg.get("today"),
           "llm_provider": bcfg.get("llm_provider"), "real_generated": bcfg.get("real_generated"), "seed": bcfg.get("seed"),
           "synthetic": bcfg.get("synthetic"), "watch_dir": _watch_dir(base),
           "started_by": st.session_state.get("user_role") or "화면"}
    rid = Runner(store, None, registry()).start(up.UPDATE, {k: v for k, v in cfg.items() if v is not None})
    data.start_worker(rid)
    return rid


def todos_section(store: Any, base: str | None, role: str | None, rx_base: str | None = None) -> None:
    """에이전트가 만든 할 일(역할별). 완료 표시와 방문 브리핑 다시 만들기 연결."""
    from axagent.track import loop

    rx_from = rx_base or base                                        # 33부: 승인 ②에서 승인된 처방도 할 일로(고른 실행)
    rows = up.all_todos(store, base) + (loop.rx_todos(store, rx_from) if rx_from else [])
    rows = sorted(rows, key=lambda x: (x["status"] == "완료", x["due"] or "9999"))
    if role:
        rows = [r for r in rows if r.get("role") == role]
    open_ = [r for r in rows if r["status"] != "완료"]
    n_rx = sum(1 for r in open_ if r.get("rx"))
    head = (f"할 일 {len(open_)}건 · 에이전트가 만든 할 일 {len(open_) - n_rx}, 승인 처방 할 일 {n_rx}" if n_rx
            else f"에이전트가 만든 할 일 {len(open_)}건")
    st.markdown(f"**{head}**" + (f" · {role}" if role else ""))
    if not rows:
        st.caption("아직 없습니다. 새 소식을 남기고 '새 소식 확인'을 누르면 생깁니다.")
        return
    for r in rows[:20]:
        rv = data.revealer(store, r["base_run"]) if r.get("base_run") else None
        name = rv.customer(r["target"]) if rv else r["target"]
        if name == r["target"] and r.get("name"):          # 32부: 표에 없는 새 계약 거래처는 새 소식에 적힌 상호
            name = f"{r['name']} ({r['target']})"
        with st.container(border=True):
            c1, c2, c3 = st.columns([5, 2, 2])
            c1.markdown(f"**{theme.esc(name)}** · {theme.esc(rv.text(r['todo']) if rv else r['todo'])}  \n{theme.esc(r['role'])} · 기한 {r['due']} · {r['kind']}"
                        + (" · 완료" if r["status"] == "완료" else ""))
            c2.link_button("방문 브리핑 다시 보기", f"/customer?run={r['base_run']}&code={r['target']}&brief=1")
            if r["status"] != "완료":
                note = c1.text_input("한 줄 메모(선택)", key=f"todo_note:{r['key']}", label_visibility="collapsed",
                                     placeholder="한 줄 메모(선택)")
                if c3.button("완료", key=f"todo_done:{r['key']}"):
                    loop.complete_todo(store, r, by=st.session_state.get("user_name") or "담당자",
                                       role=st.session_state.get("user_role") or r.get("role") or "영업 담당자", note=note or "")
                    st.session_state["flash"] = "완료를 실행 기록으로 남겼습니다(현장 기록과 같은 곳, 다음 회차 회사 안 사례에 쓰임)."
                    st.rerun()


def alerts_list(store: Any, base: str) -> None:
    """화면 안 알림(팀장 알림)."""
    rows = []
    for rid in up.update_runs_for(store, base):
        for a in (store.get(rid, "update_outcomes") or {}).get("alerts") or []:
            rows.append({"거래처": data.revealer(store, base).customer(a["target"]), "종류": a["kind"], "받는 사람": a["to"],
                         "내용": a["text"], "근거": ", ".join(a.get("evidence_ids") or [])})
    if rows:
        st.markdown(f"**알림 {len(rows)}건**")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def week_card_html(s: dict) -> str:
    """홈 '이번 주 에이전트가 한 일' 칸(숫자 다섯 개)."""
    C = theme.COLORS
    items = [("새 소식 판단", s.get("새 소식 판단", 0)), ("할 일", s.get("할 일", 0)), ("다시 조사", s.get("다시 조사", 0)),
             ("처방 다시", s.get("처방 다시", 0)), ("알림", s.get("알림", 0))]
    cells = "".join(f"<div style='flex:1;min-width:84px;padding:8px 6px;border-radius:8px;background:{C['bg']};text-align:center'>"
                    f"<div style='font-size:26px;color:{C['ink']}'>{v}</div><div style='font-size:12px;color:{C['sub']}'>{theme.esc(k)}</div></div>"
                    for k, v in items)
    foot = (f"갱신 실행 {s.get('갱신 실행', 0)}번 · 숫자는 코드가 셈, 행동은 에이전트가 고르고 코드가 검사" if s.get("갱신 실행")
            else "아직 갱신 실행 없음 · 오늘 할 일에서 새 소식을 남기고 '새 소식 확인'")
    return (f"<div style='display:flex;gap:8px;flex-wrap:wrap;margin-top:8px'>{cells}</div>"
            f"<div style='font-size:12px;color:{C['sub']};margin-top:10px'>{theme.esc(foot)}</div>")


def recent_html(store: Any, base: str, n: int = 3) -> str:
    """홈 '이번 주 에이전트가 한 일' 아래 최근 판단 n건(32부 B2): 거래처, 결정, 이유 한 줄. 누르면 고객 상세 에이전트 기록."""
    C = theme.COLORS
    rows = []
    for rid in reversed(up.update_runs_for(store, base)):
        hs = {h["target"]: h for h in store.get(rid, "update_handoffs") or [] if h.get("to") == "오케스트레이터"}
        for d in store.get(rid, "update_decisions") or []:
            act = " + ".join(d.get("actions") or [])
            if (h := hs.get(d["target"])) and (h.get("final") or {}).get("action"):
                act += f" → 오케스트레이터 {(h['final'])['action']}"
            rows.append((d["target"], act, d.get("reason") or ""))
        if len(rows) >= n:
            break
    if not rows:
        return ""
    rv = data.revealer(store, base)
    items = "".join(
        f"<a href='/customer?run={base}&code={c}&tab=agent' target='_self' style='display:block;text-decoration:none;"
        f"padding:7px 0;border-top:1px solid {C['grid']}'>"
        f"<div style='font-size:13px;color:{C['ink']}'><b>{theme.esc(rv.customer(c))}</b> · {theme.esc(a)}</div>"
        f"<div style='font-size:12px;color:{C['sub']};white-space:nowrap;overflow:hidden;text-overflow:ellipsis'>"
        f"{theme.esc(r)}</div></a>" for c, a, r in rows[:n])
    return (f"<div style='margin-top:14px;font-size:13px;color:{C['sub']}'>최근 판단 · 누르면 에이전트 기록</div>{items}")


def latest_update(store: Any, base: str) -> str | None:
    runs = up.update_runs_for(store, base)
    return runs[-1] if runs else None


def news_and_judgments(store: Any, base: str) -> None:
    """변화 화면 맨 위: 이번 주 새 소식과 에이전트 판단."""
    runs = up.update_runs_for(store, base)
    if not runs:
        return
    rv = data.revealer(store, base)
    rows = []
    for rid in runs:
        inp = store.get(rid, "update_inputs") or {}
        dec = {d["target"]: d for d in store.get(rid, "update_decisions") or []}
        for x in (inp.get("news") or []) + (inp.get("memos") or []):
            d = dec.get(x["customer_code"]) or {}
            nm = rv.customer(x["customer_code"])
            if nm == x["customer_code"] and x.get("customer_name"):
                nm = f"{x['customer_name']} ({x['customer_code']})"
            rows.append({"거래처": nm, "날짜": x.get("date", ""), "종류": x.get("kind", "영업 메모"),
                         "내용": x["content"], "에이전트 판단": " + ".join(d.get("actions") or []) or "대상 아님",
                         "검사": d.get("status", ""), "정한 쪽": d.get("by", "")})
        for code, n in (store.get(rid, "update_numbers") or {}).items():       # 주간 주문(숫자는 코드)
            if n.get("change") is None or code not in dec:
                continue
            d = dec[code]
            rows.append({"거래처": rv.customer(code), "날짜": "", "종류": "주간 주문",
                         "내용": f"주당 {n['now_week']:,.0f}원, 기준 실행 평균 {n['base_week']:,.0f}원({n['change'] * 100:+.0f}%)"
                                 + (f", 위험 상태 {n.get('state_before')} → {n.get('state_now')}" if n.get("state_now") != n.get("state_before") else ""),
                         "에이전트 판단": " + ".join(d.get("actions") or []), "검사": d.get("status", ""), "정한 쪽": d.get("by", "")})
    with theme.card("chg-news"):
        theme.card_title("이번 주 새 소식과 에이전트 판단", f"갱신 실행 {len(runs)}번 · 행동은 에이전트, 숫자와 기한은 코드")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def live_box(store: Any, base: str) -> None:
    """37부: 요청 시 실제 실행. 복사본(scripts/live_one.py)에서만 보인다. 마지막 실제 실행의 걸린 시간, 비용, 방식, 결정."""
    import os

    from axagent.track import live

    x = store.get(base, live.KEY)
    allow = os.getenv("AX_LIVE_ONE") == "1"
    if not x and not allow:
        return
    with st.container(border=True):
        st.markdown("**실제 모델로 지금 판단(새 소식 한 건)**")
        if allow:
            n = live.NEWS
            st.caption(f"넣을 새 소식 · {n['customer_code']} · {n['kind']} · {n['content']}")
            if st.button("실제 모델로 돌리기", key="live_one:btn", type="primary"):
                with st.spinner("실제 모델이 판단하는 중입니다. 1분 안팎 걸립니다."):
                    x = live.run_one(data.db_path(), by=st.session_state.get("user_role") or "화면")
                st.rerun()
        if x:
            c1, c2, c3 = st.columns(3)
            c1.metric("걸린 시간", f"{x['seconds']}초")
            c2.metric("비용", f"{x['cost_usd']:.4f}달러")
            c3.metric("방식", x["mode"])
            st.caption(live.summary_line(x) + f" · 실행 {x['run']}")
            if x["mode"] == live.FALLBACK and x.get("fallback"):
                st.warning(f"규칙 대체로 끝남 · {x['fallback'].split(': ', 1)[-1][:200]}")
