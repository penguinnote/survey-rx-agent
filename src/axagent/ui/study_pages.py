"""조사 모드 화면 여섯 (본선 지시문 C). ① 조사 설정 ② 설문 초안 검토와 공개 ③ 고객 응답 ④ 주간 보고서
⑤ 다음 질문과 실행안 비교, 결정 ⑥ 실행 후 지표. 위쪽 메뉴 '조사' 묶음.
"""

from __future__ import annotations

import os
import time
from datetime import date

import streamlit as st

from axagent.study import assets as A
from axagent.study import kpi as K
from axagent.study import plans as P
from axagent.study import report as Rp
from axagent.study import survey as S
from axagent.study.stats import mde, pct, pp, sample_size
from axagent.ui import nav, theme
from axagent.ui import study_common as U

RESPOND_BASE = os.getenv("AX_RESPOND_BASE") or "http://localhost:8502"


def respond_base() -> str:
    """응답 화면 주소. demo-start가 쓴 ~/dev/ax-reports/시연_주소.txt를 매번 읽음(터널 주소가 바뀌어도 QR이 따라 바뀜)."""
    from pathlib import Path as _P

    f = _P.home() / "dev" / "ax-reports" / "시연_주소.txt"
    try:
        t = f.read_text(encoding="utf-8").strip()
        if t.startswith("http") and os.getenv("AX_RESPOND_BASE"):
            return t
    except OSError:
        pass
    return RESPOND_BASE


def _who() -> str:
    return st.session_state.get("hdr_user") or "담당자"


# =========================================================================== ① 조사 설정
def setup() -> None:
    s = U.ss()
    sid = U.head("조사 설정", s, "setup")
    cfg = (s.get(sid) or {}).get("config") if sid else None
    new = st.toggle("새 조사 만들기", value=not sid, key="setup_new")
    base = S.default_config() if new or not cfg else cfg
    bs = A.businesses()
    with theme.card("study-setup", border=True):
        c1, c2 = st.columns(2)
        biz = c1.selectbox("사업", list(bs), index=list(bs).index(base["business"]), key="su_biz")
        if biz != base["business"]:
            base = {**S.default_config(biz)}
        product = c2.text_input("상품·주제", value=base["product"] if biz == base["business"] else bs[biz]["product"], key="su_prod")
        roles = list(A.ROLES)
        main = c1.selectbox("주 역할", roles, index=roles.index(base["main_role"]), key="su_main", format_func=lambda r: A.ROLE_LABEL.get(r, r))
        co = c2.multiselect("함께 볼 역할", [r for r in roles if r != main],
                            default=[r for r in base["co_roles"] if r != main], key="su_co", format_func=lambda r: A.ROLE_LABEL.get(r, r))
        purpose = c1.radio("조사 목적", A.PURPOSES, index=A.PURPOSES.index(base["purpose"]), horizontal=True, key="su_purpose")
        cands = base.get("candidates") or []
        if purpose == "검증":
            txt = c2.text_area("메시지 후보나 구성안(한 줄에 하나, 3~4개)", value="\n".join(cands), key="su_cands")
            cands = [x.strip() for x in txt.splitlines() if x.strip()][:4]
        segs = st.multiselect("대상 고객층", bs[biz]["segments"], default=[x for x in base["segments"] if x in bs[biz]["segments"]]
                              or bs[biz]["segments"], key="su_segs")
        chs = A.channels()
        picked = st.multiselect("모집 채널", list(chs), default=[c["name"] for c in base["channels"]], key="su_chs",
                                format_func=lambda n: f"{n} · {'노출' if chs[n]['exposed'] else '비노출'}" + (" · 확장" if chs[n]["extension"] else ""))
        channels = [{"name": n, "exposed": chs[n]["exposed"], "tablet": chs[n]["tablet"], "extension": chs[n]["extension"]} for n in picked]
        for w in S.channel_warnings({"channels": channels}):
            st.warning(w)
        c3, c4, c5 = st.columns(3)
        stage = c3.selectbox("조사 단계", A.STAGES, index=A.STAGES.index(base["stage"]), key="su_stage")
        cs = c4.date_input("캠페인 시작일", value=date.fromisoformat(base["campaign_start"]), key="su_cs")
        ce = c5.date_input("캠페인 종료일", value=date.fromisoformat(base["campaign_end"]), key="su_ce")
        sd = c3.date_input("조사 시작일", value=date.fromisoformat(base["start_date"]), key="su_sd")
        weeks = c4.number_input("주 수", 1, 8, int(base["weeks"]), key="su_weeks")
        budget = c5.number_input("예산(원)", 0, 10**10, int(base["budget"]), step=1_000_000, key="su_budget")
        st.caption("응답 날짜로 조사 단계가 자동 지정됨(캠페인 시작 전 기준선, 기간 중 캠페인 중, 종료 뒤 종료 후). 예산은 가정")
    with theme.card("study-target", border=True):
        st.subheader("목표 응답 수 도우미", anchor=False)
        b0 = float(base.get("base_rate", 0.14))
        delta = st.select_slider("확인하고 싶은 상기율 변화", options=[0.05, 0.06, 0.07, 0.08, 0.09, 0.10],
                                 value=float(base.get("target_delta", 0.08)), format_func=lambda v: pp(v, 0), key="su_delta")
        n = sample_size(b0, delta)
        U.html(f"기준 {pct(b0, 0)} {U.tag('가정')}<br>"
                   f"필요한 비노출 응답 <b>회당 {n:,}명</b> {U.tag('코드 계산')} 양측 0.05, 검정력 0.8")
        refs = base.get("references", [])
        st.caption("참고 자료 없음(공개 시연판은 가상 자료만)")
    with theme.card("study-sales", border=True):
        sales_on = st.toggle("판매 자료 연결(가상)", value=bool(base.get("sales_link")), key="su_sales",
                             help="가상 판매 자료(docs/assets/study/sales_virtual.csv)로 판매 자료가 오면 바뀌는 칸을 채움")
        st.caption("켜면 ⑤ 기대 매출(객단가와 구매 전환율), 영업과 MD의 판매 칸, ⑥ 매출 증분이 채워짐. 가상 값이라 화면과 PDF에 가상 표시")
        if sid and not new and bool(cfg.get("sales_link")) != sales_on:
            s.update_config(sid, {**cfg, "sales_link": sales_on})
            st.rerun()
    conf = {**base, "business": biz, "product": product, "sales_link": sales_on, "main_role": main, "co_roles": co, "purpose": purpose, "candidates": cands,
            "segments": segs, "channels": channels, "stage": stage, "campaign_start": cs.isoformat(), "campaign_end": ce.isoformat(),
            "start_date": sd.isoformat(), "weeks": int(weeks), "budget": int(budget), "target_delta": delta, "references": refs}
    if st.button("설문 초안 만들기", type="primary", key="su_go"):
        if new or not sid:
            sid = f"{biz}-{time.strftime('%m%d-%H%M%S')}"
            s.create(sid, conf)
        else:
            s.update_config(sid, conf)
        s.save_version(sid, S.build_draft(conf), note="초안")
        s.log(sid, "초안", "설문 초안 만들기", by=_who())
        st.session_state["study_id"] = sid
        st.success("초안을 만들었음")
        nav.link("study_draft", "설문 초안 검토와 공개")


# =========================================================================== ② 설문 초안
def _phone(qs: list[dict], pack: dict) -> str:
    """② 폰 미리보기: 응답 화면과 같은 밝은 바탕에 어두운 글자(C-추가25 0-15). 문항 번호에는 분모를 쓰지 않음."""
    ink, sub = "#1F2328", "#5E646C"
    items = [f"<div style='font-size:16px;color:{sub}'>{theme.esc(pack.get('intro', ''))}</div>"]
    for i, q in enumerate(S.order(qs)[:6], 1):
        opts = "".join(f"<div style='border:1px solid #C9CDD2;border-radius:8px;padding:6px;margin:3px 0;font-size:16px;color:{ink}'>{theme.esc(o)}</div>"
                       for o in q.get("options", [])[:5])
        if q["qtype"] == "척도":                   # 척도: 버튼에는 숫자만, 양 끝 뜻은 아래 양쪽 끝에(응답 화면과 같게)
            ends = q.get("scale_ends") or ["", ""]
            nums = "".join(f"<div style='flex:1;border:1px solid #C9CDD2;border-radius:8px;padding:6px 0;text-align:center;font-size:16px;color:{ink}'>"
                           f"{k}</div>" for k in range(1, len(q.get("options", [])) + 1))
            opts = (f"<div style='display:flex;gap:4px'>{nums}</div><div style='display:flex;justify-content:space-between;font-size:14px;"
                    f"color:{sub}'><span>{theme.esc(ends[0])}</span><span>{theme.esc(ends[-1])}</span></div>")
        box = "<div style='border:1px solid #C9CDD2;border-radius:8px;height:40px'></div>" if q["qtype"] == "짧은 주관식" else opts
        if q.get("statement"):
            box = f"<div style='font-weight:700;font-size:16px;color:{ink};margin:4px 0'>{theme.esc(q['statement'])}</div>" + box
        items.append(f"<div style='margin-top:10px'><div style='font-size:16px;color:{sub}'>{i}번</div>"
                     f"<div style='font-weight:600;font-size:17px;color:{ink}'>{theme.esc(q['text'])}</div>{box}</div>")
    return ("<div style='width:320px;border:10px solid #2E3238;border-radius:28px;padding:14px;background:#fff;max-height:640px;"
            f"overflow:hidden;color:{ink}'>{''.join(items)}</div>")


def draft() -> None:
    s = U.ss()
    sid = U.head("설문 초안 검토와 공개", s, "draft")
    if not sid:
        st.info("조사 설정에서 초안을 먼저 만듦")
        return
    st_ = s.get(sid)
    cfg = st_["config"]
    last = s.latest_version(sid)
    qs = list(last["questions"]) if last else S.build_draft(cfg)
    published = last and last["published_at"] is not None
    pk = A.pack(cfg["business"])
    cap_l, cap_r = st.columns([3, 2.4])
    cap_l.caption(f"질문 버전 v{last['version'] if last else 1} · {'공개됨' if published else '초안'}"
                  + (" · 공개 뒤 고치면 다음 버전" if published else ""))
    with cap_r:
        demo_respond(s, sid, key="dr")
    left, right = st.columns([3, 2])
    changed = False
    probs_all = S.checks(qs, cfg)
    by_q: dict = {}
    for p_ in probs_all:
        by_q.setdefault(p_["qid"], []).append(p_)
    with left:
        part_now = None
        for i, q in enumerate(S.order(qs)):
            part = q.get("part") or ("갈라지는 문항" if q.get("branch") else ("추가 문항" if q.get("added") else "핵심"))
            if q.get("branch"):
                part = "갈라지는 문항"
            if part != part_now:                       # C-추가20: 핵심 문항(잠금)과 모듈(연말 캠페인)을 나눠 보임
                part_now = part
                head = {"핵심": "핵심 문항 · 회차마다 같음, 잠금", "모듈": f"모듈 · {q.get('module', '')} (넣음, 핵심 뒤)",
                        "갈라지는 문항": "갈라지는 문항 · 해당자만", "추가 문항": "추가 문항"}.get(part, part)
                st.markdown(f"#### {head}")
            ref_tag = ""
            with theme.card(f"q-{q['qid']}", border=True):
                U.html(f"<b>{theme.esc(q.get('no') or q['qid'])}. {theme.esc(q['text'])}</b><br>"
                           + U.tags(*[x for x in (q.get("source", "고정"), ref_tag, q["qtype"]) if x]) + (U.ai_tag(q) if q.get("model") else "") + f"<div style='font-size:16px;color:#A9A6A8;margin-top:4px'>"
                           f"대상 {theme.esc(q.get('audience', '전원'))} · 쓰임 {theme.esc(q.get('uses', {}).get('metric', ''))}, "
                           f"{theme.esc(', '.join(q.get('uses', {}).get('roles', [])))}</div>")
                if q.get("options"):
                    st.caption(" / ".join(q["options"]).replace("~", "\\~"))
                if q.get("suggest"):
                    st.caption(f"보기 추가 제안 · {q['suggest']}")
                if q.get("from_evidence"):
                    U.html(U.tag("근거 서랍에서 온 문항", "근거 부족"))
                core = q.get("part") == "핵심" or q.get("branch") or (q.get("locked") and not q.get("part"))
                if core:                                   # C-추가25 1-2: 핵심 문항만 잠금, 모듈 문항은 고칠 수 있음
                    st.caption(f"잠금 · {q.get('lock_reason', '캠페인 전후 비교용')}")
                    continue
                for p_ in by_q.get(q["qid"], []):          # 저장하면 기존 문항 검사가 바로 돌고 결과가 문항 옆에
                    U.html(f"<div style='font-size:16px;color:{'#F0443A' if p_['block'] else '#A9A6A8'}'>{'막음' if p_['block'] else '확인'} · "
                           f"{theme.esc(p_['kind'])} · {theme.esc(p_['message'][:80])}</div>")
                if q.get("why"):
                    with st.expander("자세히"):
                        st.caption(f"이유 · {q['why']} · 근거 {', '.join(q.get('evidence', []))}")
                if q.get("source") in (A.AI, "AI 제안") and not q.get("decided"):   # C-추가25 1-3: AI 제안 문항도 같은 세 버튼
                    act, val = U.decision_buttons(f"dq_{q['qid']}", "초안에 넣기", edit_text=q["text"])   # C-추가31 1-1
                    if act:
                        from axagent.study import decisions as R

                        R.log_decision(sid, "② 문항 제안", f"{q.get('no', q['qid'])}번 {q['text'][:30]}", act, reason=val if act == "보류" else "",
                                       before=q["text"], after=val if act == "수정" else "")
                        for x in qs:
                            if x["qid"] == q["qid"]:
                                if act == "수정":
                                    x["text"] = val
                                x["decided"] = act
                        if act == "보류":
                            qs = [x for x in qs if x["qid"] != q["qid"]]
                        changed = True
                c1, c2, c3, c4 = st.columns(4)
                if c1.button("고치기", key=f"ed_{q['qid']}"):
                    st.session_state[f"editing_{q['qid']}"] = True
                if c2.button("빼기", key=f"del_{q['qid']}"):
                    qs = [x for x in qs if x["qid"] != q["qid"]]
                    changed = True
                if c3.button("위로", key=f"up_{q['qid']}") and q.get("added"):
                    ad = [x for x in qs if x.get("added")]
                    j = ad.index(q)
                    if j > 0:
                        ad[j - 1], ad[j] = ad[j], ad[j - 1]
                        qs = [x for x in qs if not x.get("added")] + ad
                        changed = True
                if c4.button("다시 제안", key=f"re_{q['qid']}"):
                    from axagent.study import ai

                    qs = [ai.repropose(x, cfg, llm=U.study_llm(), base=qs, study_id=sid) if x["qid"] == q["qid"] else x for x in qs]
                    changed = True
                if st.session_state.get(f"editing_{q['qid']}"):
                    t = st.text_input("문구", value=q["text"], key=f"t_{q['qid']}")
                    o = st.text_input("보기(;로 나눔)", value=";".join(q.get("options", [])), key=f"o_{q['qid']}")
                    if st.button("저장", key=f"sv_{q['qid']}"):
                        for x in qs:
                            if x["qid"] == q["qid"]:
                                x.update({"text": t.strip(), "options": [y.strip() for y in o.split(";") if y.strip()],
                                          "edited_by": _who()})
                        st.session_state.pop(f"editing_{q['qid']}", None)
                        changed = True
        with st.expander("담당자 문항 더하기"):
            t = st.text_input("문구", key="add_t")
            ty = st.selectbox("형식", ["객관식", "모두 고르기", "척도"], key="add_ty")
            o = st.text_input("보기(;로 나눔)", key="add_o")
            if st.button("더하기", key="add_go") and t.strip():
                n = sum(1 for x in qs if x["qid"].startswith("H")) + 1
                qs.append({"qid": f"H{n}", "text": t.strip(), "qtype": ty, "options": [y.strip() for y in o.split(";") if y.strip()],
                           "source": A.STAFF, "added": True, "audience": "전원", "condition": [],
                           "uses": {"metric": "담당자 추가", "roles": [A.ROLE_SHORT[cfg["main_role"]]]}})
                changed = True
    if changed:
        s.save_version(sid, qs, note="초안 수정" + (" · 공개 뒤 수정이라 새 버전" if published else ""))
        st.rerun()
    with st.expander("버전 기록"):
        vers = [s.version(sid, n_) for n_ in range(1, (last["version"] if last else 0) + 1)]
        rows_v, prev = [], None
        for v_ in [x for x in vers if x]:
            cur = {q["qid"]: (q["text"], tuple(q.get("options") or [])) for q in v_["questions"]}
            diff = [k for k in cur if prev is not None and cur.get(k) != prev.get(k)] if prev is not None else []
            rows_v.append({"버전": f"v{v_['version']}", "시각": time.strftime("%m/%d %H:%M", time.localtime(v_.get("created_at") or 0)),
                           "공개": "공개" if v_.get("published_at") else "초안", "바뀐 문항": ", ".join(diff) or "-", "이유": v_.get("note") or ""})
            prev = cur
        U.table_html(rows_v)
    with right:
        mx = max([p_["n"] for p_ in S.paths(qs)] or [0])
        U.html(f"<div style='font-size:17px;margin-bottom:8px'>전체 {len(qs)}문항 · 한 사람 최대 {mx}문항</div>")
        U.html(_phone(qs, pk))
        with theme.card("q-paths", border=True):
            st.subheader("갈림길 보기", anchor=False)
            ps = S.paths(qs)
            import pandas as pd

            st.dataframe(pd.DataFrame([{"응답자 유형": p["label"], "갈라지는 문항": p["branch"] or "", "문항 수": p["n"],
                                        "예상 시간": f"{p['seconds'] // 60}분 {p['seconds'] % 60}초"} for p in ps]),
                         hide_index=True, height=240)
        probs = S.checks(qs, cfg)
        block = S.blocking(probs)
        with theme.card("q-checks", border=True):
            st.subheader(f"검사 · 막는 것 {len(block)}건", anchor=False)
            for p in probs:
                U.html(("🔴 " if p["block"] else "⚪ ") + f"<b>{theme.esc(p['qid'])}</b> {theme.esc(p['kind'])}<br>"
                           f"<span style='font-size:.75rem;color:#6F757D'>{theme.esc(p['message'])}</span>")
            st.caption("고정 문항의 기존 검사 결과는 확인만(잠금이라 고치지 않음). 다른 모델 검토는 P2")
        fq, dropped = S.fit(qs, cfg)
        if dropped:
            st.warning(f"응답 시간이나 문항 수 상한을 넘음. AI 문항부터 빼면 공개 가능 · {', '.join(dropped)}")
            if st.button("AI 문항 빼고 저장", key="fit_go"):
                s.save_version(sid, fq, note=f"상한 맞춤({', '.join(dropped)} 뺌)")
                st.rerun()
        if st.button("공개", type="primary", disabled=bool(block), key="pub_go"):
            r = S.publish(s, sid, qs, note="담당자 공개")
            if r["ok"]:
                st.success(f"질문 버전 v{r['version']} 공개")
                st.rerun()
        if published:
            _links(s, sid, last)


def respond_link(s, sid: str, channel: str = "자사몰") -> str | None:
    """공개된 최신 버전의 응답 주소(시연 응답 장면용, 자사몰 QR 접점)."""
    v = s.latest_version(sid, published=True)
    keys = ((v or {}).get("access") or {}).get("keys") or {}
    if not v or channel not in keys:
        return None
    return S.respond_url(sid, v["version"], channel, keys[channel], respond_base())


def demo_respond(s, sid: str, *, key: str) -> None:
    """C-추가25 3-4: QR과 [이 컴퓨터에서 응답 화면 열기](새 탭). 폰이 연결 안 될 때 대신 씀. [새로 고침] 한 번."""
    url = respond_link(s, sid)
    if not url:
        return
    from axagent.ui import qr

    with st.container(horizontal=True, gap="small", horizontal_alignment="right"):
        with st.popover("응답 QR", key=f"{key}_qr"):
            U.html(qr.svg(url, scale=4))
            st.caption("발표자 폰으로 찍어 응답")
        st.link_button("이 컴퓨터에서 응답 화면 열기", url, key=f"{key}_open")
        if st.button("새로 고침", key=f"{key}_refresh"):
            st.rerun()


@st.fragment(run_every=3)
def _watch_new(s, sid: str) -> None:
    """응답 수가 늘면 화면 전체를 다시 그림(3초마다 확인, 5초 안팎 반영). 늘지 않으면 아무것도 그리지 않음."""
    n = s.count(sid)
    last = st.session_state.get("_rp_count")
    st.session_state["_rp_count"] = n
    if last is not None and n > last:
        st.rerun(scope="app")


def _links(s, sid: str, v: dict) -> None:
    from axagent.ui import qr

    acc = v.get("access") or {}
    st.subheader(f"응답 링크 · v{v['version']}", anchor=False)
    for ch, k in (acc.get("keys") or {}).items():
        url = S.respond_url(sid, v["version"], ch, k, respond_base(), tablet=ch == "행사장 태블릿")
        c1, c2 = st.columns([1, 3])
        U.html(qr.svg(url, scale=3), c1)
        c2.markdown(f"**{ch}**" + (" · 태블릿 행사장 모드" if ch == "행사장 태블릿" else ""))
        c2.code(url, language=None)
        if ch == "자사몰":
            c2.link_button("이 컴퓨터에서 응답 화면 열기", url, key=f"open_{ch}")


# =========================================================================== ③ 고객 응답
def responses() -> None:
    s = U.ss()
    sid = U.head("고객 응답", s, "resp")
    if not sid:
        st.info("조사가 없음")
        return
    v = s.latest_version(sid, published=True)
    if not v:
        st.info("공개한 설문이 없음. 설문 초안 검토와 공개에서 공개")
        return
    rs = s.responses(sid)
    c = st.columns(4)
    theme.metric(c[0], "응답 수", f"{len(rs):,}")
    by = {}
    for r in rs:
        by[r.get("channel")] = by.get(r.get("channel"), 0) + 1
    for i, (ch, n) in enumerate(sorted(by.items())[:3], 1):
        theme.metric(c[i], ch, f"{n:,}")
    if any(r.get("virtual") for r in rs):
        U.html(U.tag("가상 응답 포함", "가상") + " 시연용 가상 응답 600건 + 현장 입력")
    _links(s, sid, v)
    st.caption("휴대폰 크기로 띄운 응답 화면에서 한 건 넣으면 이 화면과 보고서 응답 수가 하나 늘어남")
    if st.button("새로 고침", key="resp_reload"):
        st.rerun()
    import pandas as pd

    last = sorted(rs, key=lambda r: -r["submitted_at"])[:10]
    st.dataframe(pd.DataFrame([{"응답 ID": r["resp_id"], "접점": r.get("channel"), "노출": "노출" if r.get("exposed") else "비노출",
                                "버전": f"v{r['version']}", "제출": time.strftime("%m/%d %H:%M", time.localtime(r["submitted_at"])),
                                "가상": "가상" if r.get("virtual") else "현장"} for r in last]), hide_index=True)


# =========================================================================== ④ 주간 보고서
def _waiting(s, sid: str) -> bool:
    """C-추가31 2-4: 응답이 없는 사업은 빈 화면 대신 응답 대기 안내와 그 사업의 입력값."""
    if s.count(sid):
        return False
    cfg = s.get(sid)["config"]
    segs = cfg.get("segments") or []
    seg_txt = ", ".join((x.get("name") if isinstance(x, dict) else str(x)) for x in segs[:4]) or "설정의 대상 고객층"
    with st.container(border=True, key="wait_box"):
        st.markdown(f"<div class='dsh-pt'>응답 대기 · {theme.esc(cfg.get('business', ''))}</div>"
                    "<div style='font-size:18px;margin-top:6px'>인스탁스와 같은 흐름 · 응답이 들어오면 같은 기준으로 집계</div>"
                    f"<div style='font-size:16px;margin-top:8px'>상품·주제 · {theme.esc(cfg.get('product', ''))}</div>"
                    f"<div style='font-size:16px'>대상 고객층 · {theme.esc(seg_txt)}</div>"
                    f"<div style='font-size:16px'>접점 · {theme.esc(', '.join(c['name'] for c in cfg.get('channels') or []))}</div>"
                    "<div class='dsh-sub' style='margin-top:6px'>② 설문 초안에서 공개하고 응답 화면(QR)으로 받으면 ④ 보고서와 ⑤ 실행안이 채워짐</div>",
                    unsafe_allow_html=True)
    return True


def report_page() -> None:
    """④ 주간 보고서 = 루틴 화면(C-추가21 2회차, 시안 report_mock). 역할 탭은 같은 배치에서 지표만 바꾼다."""
    s = U.ss()
    sid = U.picker(s, "report") if hasattr(U, "picker") else None
    if not sid:
        st.info("조사가 없음")
        return
    if _waiting(s, sid):
        return
    c_role, c_stage, c_live = st.columns([2.4, 1.8, 2.8])
    with c_role:
        role = st.radio("역할", ["브랜딩", "영업", "MD"], horizontal=True, key="rp_role", label_visibility="collapsed", format_func=lambda r: A.ROLE_LABEL.get(r, r))   # 같은 배치, 지표만 바뀜
    with c_stage:
        stage_lab = st.radio("회차", ["캠페인 전", "캠페인 후"], horizontal=True, key="rp_stage", label_visibility="collapsed")
        stage = "사후" if stage_lab == "캠페인 후" else "기준선"
    with c_live:
        demo_respond(s, sid, key="rp")
    _watch_new(s, sid)
    d = U.state(s, sid)
    from axagent.ui import study_dash

    study_dash.render(s, sid, d, role, stage=stage)
    _req_kpi(s, sid, d, role)                         # C-추가31 1-3: 과제 표의 KPI 칸 전부
    from axagent.study import pdf as PDF

    with st.container(horizontal=True, gap="small"):          # C-추가25 M-3: [보고서 내려받기] 옆에 [회의안 내려받기 · 안건 n]
        __import__("axagent.ui.study_home", fromlist=["downloads"]).downloads(s, sid, role, key="rp2")
    c1, c2, c3, _ = st.columns([1, 1, 1, 5])
    if PDF.available() and c1.button("가로 한 장 PDF", key="rp_pdf_make"):
        st.session_state["rp_pdf_bytes"] = PDF.dash_pdf(s, sid, role=role)
        st.session_state["rp_pdf_role"] = role
    if st.session_state.get("rp_pdf_bytes"):
        c2.download_button("PDF 내려받기", st.session_state["rp_pdf_bytes"], file_name=f"주간보고서_{st.session_state.get('rp_pdf_role', role)}.pdf",
                           mime="application/pdf", key="rp_pdf")
    if c3.button("주 마감 고정본", key="rp_freeze"):
        v = Rp.freeze(s, sid, d["rep"])
        st.success(f"고정본 v{v}")


def _req_kpi(s, sid: str, d: dict, role: str) -> None:
    """요구 KPI 표(역할별): 값, 전후 변화, 판정, 출처(조사, 후기 자료, 가상 판매, 가상 재고·가정 원가)."""
    from axagent.study import aggregate as G
    from axagent.study import kpi_req as KR

    key = ("reqkpi", U._stamp(s, sid), role)
    if key not in U._CACHE:
        mkey = ("post_m", U._stamp(s, sid))              # 캠페인 후 집계는 역할과 상관없이 한 번만
        if mkey not in U._CACHE:
            U._CACHE[mkey] = G.run(s, sid, store_result=False, stage="종료 후") if any((r.get("stage") or "") == "종료 후" for r in s.responses(sid)) else None
        U._CACHE[key] = KR.table(s, sid, d["m"], U._CACHE[mkey], role)
    with st.container(border=True, key="rp_reqkpi"):
        st.markdown(f"<div class='dsh-pt'>요구 KPI 표 · {A.ROLE_LABEL.get(role, role)}</div>"
                    "<div class='dsh-sub'>과제 표의 KPI 칸 전부 · 가상 판매와 가상 재고·가정 원가는 시연용 가상 자료 · 판매·재고는 캠페인 접점과 비교 접점의 이중 차이</div>",
                    unsafe_allow_html=True)
        U.table_html(U._CACHE[key])
    skey = ("reqsec", U._stamp(s, sid), role)
    if skey not in U._CACHE:
        U._CACHE[skey] = KR.sections(s, sid, d["m"], role)
    with st.container(border=True, key="rp_reqsec"):         # C-추가31 2장: 과제 표 '받고 싶은 결과물' 칸
        st.markdown(f"<div class='dsh-pt'>받고 싶은 결과물 · {A.ROLE_LABEL.get(role, role)}</div>", unsafe_allow_html=True)
        for t, ls in U._CACHE[skey]:
            st.markdown(f"<div style='font-size:18px;font-weight:700;margin-top:8px'>{theme.esc(t)}</div>"
                        + "".join(f"<div style='font-size:16px'>· {theme.esc(x)}</div>" for x in ls), unsafe_allow_html=True)


def _summary(rep: dict, m: dict) -> None:
    sm = rep["summary"]
    with theme.card("rp-0", border=True):
        st.subheader("0. 이번 주 요약", anchor=False)
        cols = st.columns(4)
        for i, c in enumerate(sm["cards"]):
            with cols[i]:
                U.html(f"<div style='font-size:.78rem;color:#6F757D'>{theme.esc(c['title'])}</div>"
                           f"<div style='font-size:1.6rem;font-weight:700'>{theme.esc(c['number'])}</div>"
                           f"<div style='font-size:.8rem'>{theme.esc(c['sentence'])}</div>" + U.tags(c["strength"], "코드 계산")
                           + (f"<div style='font-size:.74rem;color:#0E7C8C'>{theme.esc(c['compare'])}</div>" if c.get("compare") else "")
                           + f"<div style='font-size:.74rem;margin-top:4px'>그래서 정할 것<br><b>{theme.esc(c['decide'])}</b></div>")
                U.ev_button("근거", c["evidence"], f"ev_card_{i}")
        if sm["limit"]:
            with cols[3]:
                U.html(f"<div style='border-left:3px solid #E5484D;padding-left:8px'><div style='font-size:.78rem;color:#C9333A'>한계</div>"
                           f"<b>{theme.esc(sm['limit']['title'])}</b><div style='font-size:.8rem'>{theme.esc(sm['limit']['sentence'])}</div></div>")
                U.ev_button("근거", sm["limit"]["evidence"], "ev_limit")
        stt = sm["status"]
        U.html(f"<div style='font-size:.8rem;color:#5E646C'>총 응답 {stt['total']} · 남긴 응답 {stt['kept']} · 뺀 응답 {stt['excluded']} · "
                   + " · ".join(f"{k} {v}" for k, v in stt["by_channel"].items())
                   + f" · 경고 {stt['warnings']} · 새 단서 {stt['clues']}</div>")


def _sec1(m: dict, cfg: dict) -> None:
    from axagent.study import reference as R

    with theme.card("rp-1", border=True):
        st.subheader("1. 지금 무엇을 떠올리나", anchor=False)
        st.caption("대표 숫자는 비노출(외부 모집) 응답. 접점별 값은 나란히")
        refs = {r.get("metric"): r for r in R.items() if r.get("metric")}
        out = ""
        for k in ("recall", "recall_total", "recall_fuji", "substitute", "generic", "distinction", "message", "gift"):
            r = m["metrics"][k]
            ref = refs.get(k)
            rtxt = f"{R.label(ref)} {ref.get('value', '')} · {ref.get('note', '')}" if ref else ""
            out += U.rate_line(G_NAMES[k], r, ref=rtxt)
        U.html(out)
        c = st.columns(3)
        for i, k in enumerate(("recall", "generic", "message")):
            U.ev_button(f"근거 · {G_NAMES[k]}", f"M-{k}", f"ev_m_{k}", c[i])
        import pandas as pd

        rows = []
        for ch, mm in m["by_channel"].items():
            rows.append({"접점": ch, **{G_NAMES[k]: pct(mm[k]["p"]) for k in ("recall", "generic", "message", "gift")}})
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        if len(m["stages"]) > 1:
            st.caption("조사 단계 둘 이상 · 기준선 대비 차이와 판정 기준은 ⑥ 실행 후 지표")
        else:
            st.caption("조사 단계 하나(기준선) · 기준선 대비 차이는 종료 후 조사에서 채움")
        q4 = pd.DataFrame([{"브랜드": r["option"], "보조 인지(비노출)": r["p"]} for r in m["q4"]["all"] if r["option"] not in ("기타",)])
        fun = m["funnel"]
        U.html(f"깔때기(비노출) · 인지 {pct(fun.get('aware', {}).get('p'))} · 써 봄 {pct(fun.get('tried', {}).get('p'))} · "
                   f"보유 {pct(fun.get('own', {}).get('p'))} {U.tag('코드 계산')}")
        import altair as alt

        theme.chart(alt.Chart(q4).mark_bar(color="#18A2B8").encode(x=alt.X("보조 인지(비노출):Q", axis=alt.Axis(format="%")),
                                                                   y=alt.Y("브랜드:N", sort="-x", title=None)).properties(height=160))
        g = m["gap"]
        U.html(f"<div style='font-size:.8rem'>노출군 차이(상관으로만) · 본 사람 {pct(g['seen']['p'])}, 못 본 사람 {pct(g['unseen']['p'])}, "
                   f"차이 {pp(g['diff'])} (구간 {pp(g['lo'])}~{pp(g['hi'])})</div>")
        if not R.available():
            st.caption("참고 자료 없음")


G_NAMES = {"recall": "인스탁스 최초 상기율", "recall_total": "인스탁스 총상기율", "recall_fuji": "후지 총상기율", "recall_company": "최초 상기(인스탁스 또는 후지)", "substitute": "대체재 언급", "generic": "통칭 비율(폴라로이드)",
           "distinction": "제품 구분", "message": "메시지 인식", "gift": "연말 선물 고려율"}


def _sec2(m: dict, rep: dict) -> None:
    with theme.card("rp-2", border=True):
        st.subheader("2. 누가 새로 쓸까", anchor=False)
        U.html(U.map_html(m["map"]))
        for key in m["map"]["targets"]:
            b = next(x for x in m["map"]["boxes"] if x["key"] == key)
            q = (b["reps"] or [{}])[0]
            U.html(f"<div style='border:1px solid #E5484D;border-radius:8px;padding:8px;margin-top:6px'>"
                       f"<b>기회 타깃 · {theme.esc(b['state'])} × {theme.esc(b['purpose'])}</b> {U.tag(Rp.strength(b['recall']))}{U.tag('코드 계산')}<br>"
                       f"<span style='font-size:.8rem'>응답 비율 {pct(b['share'])}, 비노출 상기율 {pct(b['recall']['p'])}(전체 {pct(m['map']['overall']['p'])}), "
                       f"선물 고려율 {pct(b['gift']['p'])}, 연상 브랜드 {theme.esc(', '.join(b['top_brands']) or '없음')}</span><br>"
                       f"<span style='font-size:.85rem'>고객 말 · “{theme.esc(q.get('text', ''))}” {U.tag('응답')}{theme.esc(q.get('id', ''))}</span>"
                       + (f"<br><span style='font-size:.78rem;color:#6F757D'>반대 의견 · “{theme.esc(b['against']['text'])}” "
                          f"({theme.esc(b['against']['id'])}, 14번 {theme.esc(b['against'].get('q14') or '')}점)</span>" if b.get("against") else "")
                       + "</div>")
            U.ev_button("근거", f"B-{key}", f"ev_box_{key}")
        st.caption("코드 조건 · 새 고객 상자(선물용·본인용 × 미경험·미보유) 중 비노출 상기율이 전체보다 낮고 응답 비율 10% 이상")
        _slot_sentences(rep, "target")


def _slot_sentences(rep: dict, slot: str) -> None:
    for x in rep.get("sentences", {}).get(slot, []):
        U.html(f"<div style='font-size:.85rem'>{theme.esc(x['text'])} {U.tags(x['kind'], x.get('strength', ''))}{U.ai_tag(x)}</div>")


def _sec3(m: dict, rep: dict) -> None:
    import altair as alt
    import pandas as pd

    with theme.card("rp-3", border=True):
        st.subheader("3. 어떤 순간에 쓸까", anchor=False)
        cl = m["clusters"]
        st.caption(f"묶음표 v{cl['table_version']}{'(확정)' if cl['confirmed'] else '(확정 전)'} · {cl['method']}"
                   + (f" · 정답 꼬리표 대비 세 측면 모두 맞음 {pct(cl['accuracy']['all']['rate'])}" if cl.get("accuracy") else ""))
        cols = st.columns(3)
        for i, (asp, a) in enumerate(cl["aspects"].items()):
            df = pd.DataFrame([{"묶음": r["name"], "응답 수": r["n"]} for r in a["rows"]])
            with cols[i]:
                st.markdown(f"**{a['name']}**")
                theme.chart(alt.Chart(df).mark_bar(color="#21A86B").encode(x="응답 수:Q", y=alt.Y("묶음:N", sort="-x", title=None))
                            .properties(height=150))
                for r in a["rows"][:2]:
                    U.ev_button(f"근거 · {r['name']}", f"C-{r['cid']}", f"ev_c_{r['cid']}")
        for x in rep["sentences"].get("moments", []):
            U.html(f"<div style='font-size:.85rem'>{theme.esc(x['text'])} {U.tags(x['kind'], x['strength'])}{U.ai_tag(x)}</div>")
            if x.get("evidence"):
                U.ev_button("근거", x["evidence"][0], f"ev_s_{x['evidence'][0]}_{hash(x['text']) % 10000}")
        st.caption(rep.get("ai", {}).get("method", ""))


def _sec4(m: dict, rep: dict) -> None:
    import altair as alt
    import pandas as pd

    with theme.card("rp-4", border=True):
        st.subheader("4. 무엇에 공감할까", anchor=False)
        df = pd.DataFrame([{"이유": r["option"], "비율": r["p"]} for r in m["values"] if r["option"] not in ("기타", "해당 없음")])
        theme.chart(alt.Chart(df).mark_bar(color="#EE6B9E").encode(x=alt.X("비율:Q", axis=alt.Axis(format="%")),
                                                                   y=alt.Y("이유:N", sort="-x", title=None)).properties(height=150))
        _slot_sentences(rep, "values")
        st.markdown("**메시지 후보**")
        for x in rep["messages"]:
            U.html(f"<div style='font-size:.85rem'>{theme.esc(x['text'])} {U.ai_tag(x)}{U.tags(x.get('status', ''))}"
                       + (f"<span style='font-size:.72rem;color:#6F757D'> 바탕 고객 답 {theme.esc(x.get('quote_id') or '')}, 묶음 겹침 {x.get('n_basis', 0)}건</span>")
                       + ("" if not x.get("problems") else f" <span style='color:#C9333A;font-size:.72rem'>{theme.esc(', '.join(x['problems']))}</span>")
                       + "</div>")


def _sec5(m: dict, rep: dict) -> None:
    import pandas as pd

    with theme.card("rp-5", border=True):
        st.subheader("5. 어디서 만날까", anchor=False)
        rows = {r["option"]: {"정보 접점": r["option"], "전체": pct(r["p"])} for r in m["touchpoints"]}
        for t, v in m["segment_touchpoints"].items():
            for r in v:
                rows[r["option"]][t.replace("|", " × ")] = pct(r["p"])
        st.dataframe(pd.DataFrame(list(rows.values())), hide_index=True)
        n2 = m["branch"].get("N2", [])
        if n2:
            st.markdown("**참여 방식 반응(사 볼 조건, 해당자)**")
            st.dataframe(pd.DataFrame([{"조건": r["option"], "비율": pct(r["p"]), "응답": f"{r['num']}/{r['den']}"} for r in n2]),
                         hide_index=True)
        st.caption("노출 경로(15번, 비노출) · " + ", ".join(f"{r['option']} {pct(r['p'], 0)}" for r in m["exposure"]))
        _slot_sentences(rep, "touchpoints")


def _sec6(m: dict) -> None:
    with theme.card("rp-6", border=True):
        st.subheader("6. 주간 흐름", anchor=False)
        ch = U.trend_chart(m, m["versions"])
        if ch is not None:
            theme.chart(ch)
        st.caption("날짜별 누적 비노출 상기율과 95% 구간 띠, 날짜별 응답 수. 빨간 점선은 질문 버전 공개")


def _sec7(s, sid: str, m: dict) -> None:
    with theme.card("rp-7", border=True):
        st.subheader(f"7. 새 단서와 경고 · 경고 {len(m['warnings'])} · 새 단서 {len(m['clues'])}", anchor=False)
        sent = set((s.get_art(sid, "sent_followups") or {}).get("ids", []))
        for n in m["clues"]:
            U.html(f"<div style='border-left:3px solid #18A2B8;padding-left:8px;margin:4px 0'><b>{theme.esc(n['title'])}</b><br>"
                       f"<span style='font-size:.78rem'>{theme.esc(n['detail'])}</span><br>"
                       + "".join(f"<span style='font-size:.75rem;color:#5E646C'>“{theme.esc(q['text'])}” {theme.esc(q['id'])}</span><br>"
                                 for q in n.get("quotes", [])[:2])
                       + (f"<span style='font-size:.75rem'>AI 후보 · {theme.esc(n['guess']['brand'])}({theme.esc(n['guess']['kind'])}) "
                          f"{theme.esc(n['guess']['why'])} {U.ai_tag(n['guess'])}</span>" if n.get("guess") else "") + "</div>")
            _send(s, sid, n["nid"], sent)
        for w in m["warnings"]:
            U.html(f"<div style='border-left:3px solid #F2A33A;padding-left:8px;margin:4px 0'><b>{theme.esc(w['kind'])}</b> "
                       f"{theme.esc(w['title'])}<br><span style='font-size:.78rem'>{theme.esc(w.get('detail', ''))}</span></div>")
            if w.get("follow"):
                _send(s, sid, w["wid"], sent)
        hist = s.history(sid, "followup_decision")
        if hist:
            st.markdown("**채택한 후속 질문**")
            for h in hist:
                x = h["data"]
                st.caption(f"{x['fid']} · {x['decision']} · 출처 {x['source']}" + (f" · {x['question']['qid']}" if x.get("question") else ""))


def _send(s, sid: str, src: str, sent: set) -> None:
    if src in sent:
        st.caption("⑤로 보냄")
    elif st.button("⑤로 보내기", key=f"send_{src}"):
        cur = s.get_art(sid, "sent_followups") or {"ids": []}
        cur["ids"].append(src)
        s.put(sid, "sent_followups", cur, by=_who())
        st.rerun()


def _sec8(m: dict, rep: dict) -> None:
    from axagent.study import reference as R

    with theme.card("rp-8", border=True):
        st.subheader("8. 실행안 재료와 한계", anchor=False)
        mt = rep["materials"]
        st.markdown("타깃 후보 · " + ", ".join(t.replace("|", " × ") for t in mt["targets"]))
        st.markdown("메시지 후보 · " + " / ".join(x["text"] for x in rep["messages"]))
        st.markdown("참여 방식 근거 · " + ", ".join(f"{o} {pct(p, 0)}" for o, p, _ in mt["participation"][:5]))
        nav.link("study_plans", "⑤에서 실행안 만들기")
        c = m["counts"]
        st.caption(f"뺀 응답 {c['excluded']}건 · " + ", ".join(f"{k} {v}" for k, v in c["excluded_by"].items())
                   + f" · 14세 미만 종료 {c['under14']}건 · 응답자 기준(가중치 없음) · "
                   + ("쓴 참고 자료 " + ", ".join(R.summary()["files"]) if R.available() else "참고 자료 없음"))
        import pandas as pd

        st.dataframe(pd.DataFrame([{"문항": q["qid"], "보인 수": q["shown"], "건너뜀": pct(q["skip"]), "해당 없음": pct(q["none"]),
                                    "기타": pct(q["other"]), "예상 시간": f"{q['seconds']}초", "제안": q["suggest"]} for q in m["quality"]]),
                     hide_index=True, height=220)


# =========================================================================== ⑤ 후속 질문과 실행안
def plans_page() -> None:
    s = U.ss()
    sid = U.head("후속 질문과 실행안", s, "plans")
    if not sid:
        st.info("조사가 없음")
        return
    if _waiting(s, sid):
        return
    d = U.state(s, sid)
    m, rep, cfg = d["m"], d["rep"], d["cfg"]
    role = st.radio("역할", list(A.ROLES), horizontal=True, key="pl_role", format_func=lambda r: A.ROLE_LABEL.get(r, r))
    tab_f, tab_i, tab_p = st.tabs(["후속 질문", "내 아이디어 넣기", "실행안 비교와 결정"])
    with tab_f:
        _followup_tab(s, sid, m)
    with tab_i:
        from axagent.ui import study_idea

        study_idea.render(s, sid, d, role)
    with tab_p:
        _plans_tab(s, sid, d, role)


def friendly(c: dict) -> tuple[str, str]:
    """후속 질문 카드 제목(뜻이 바로 읽히는 한 문장)과 근거 숫자 하나. 출처 ID와 정의상 당연한 숫자는 넣지 않는다."""
    import re as _re

    src, t, n = c.get("source", ""), c.get("title", ""), c.get("n", 0)
    if src.startswith("W-MISMATCH"):
        g = _re.search(r"선물 이야기 ([\d.]+)%", t)
        x = float(g.group(1)) if g else None
        state = src.split("-")[2] if src.count("-") >= 2 else "미경험"
        word = "절반" if x is not None and 45 <= x <= 55 else (f"{x:.0f}%" if x is not None else "상당수")
        return (f"연말 계획 없다는 {state}층 {word}가 주관식에선 선물 이야기 · 숨은 선물 수요",
                f"선물 이야기 {x:.0f}% · 응답 {n}명" if x is not None else f"응답 {n}명")
    if src.startswith("W-SHORT"):
        g = _re.search(r"응답 (\d+)명", t)
        k = g.group(1) if g else n
        seg = t.split(" 상자")[0]
        return (f"{seg} 응답 {k}명뿐 · {c.get('need', 0)}명 더 모으면 비교 가능", f"지금 {k}명 · 필요 30명")
    if src == "N-SUB":
        return (f"가장 먼저 떠올린 답에 휴대폰·인생네컷류 {n}명 · 대체재와 경쟁", f"응답 {n}명")
    if src.startswith("N-NEW"):
        g = _re.search(r"'([^']+)'", t)
        return (f"'{g.group(1) if g else '새 장면'}' 이야기 {n}건 · 새 장면 후보", f"응답 {n}건")
    if src.startswith("N-UNK"):
        return (f"사전에 없는 '{c.get('term', '')}' {n}건 · 브랜드인지 확인", f"응답 {n}건")
    if src == "내 아이디어":
        return (t, f"응답 {n}건")
    return (_re.sub(r"\b[A-Z]+(-[A-Z0-9가-힣·]+)+\b", "", t).strip(), f"응답 {n}건")


def _followup_tab(s, sid: str, m: dict) -> None:
    last = s.latest_version(sid)
    cards = P.followups(m, last["questions"] if last else [], llm=U.study_llm(), cfg=s.get(sid)["config"],
                        extra=(s.get_art(sid, "extra_followups") or {}).get("cards"), snapshot=s.get_art(sid, "ai_snapshot"))
    sent = set((s.get_art(sid, "sent_followups") or {}).get("ids", []))
    done = {h["data"]["fid"]: h["data"] for h in s.history(sid, "followup_decision")}
    gden = {f"{b['state']}|{b['purpose']}": (b.get("gift") or {}).get("den", 0) for b in m["map"]["boxes"]}
    keep = []
    for c in cards:                                   # C-추가25 1-1: 표본 부족 카드는 고객층 지도·근거 서랍과 같은 응답 수로 다시 셈
        if c.get("source", "").startswith("W-SHORT"):
            parts = c["source"].split("-", 2)[-1].rsplit("-", 1)
            key = "|".join(parts) if len(parts) == 2 else ""
            den = gden.get(key)
            if den is not None:
                if den >= 30:
                    continue
                c = {**c, "title": f"{key.replace('|', ' × ')} 상자 비노출 응답 {den}명", "need": 30 - den, "box": key}
        keep.append(c)
    cards = keep
    picked = [c for c in cards if c["source"] in sent or c["fid"] in done or c["source"] == "내 아이디어"]
    rest = sorted([c for c in cards if c not in picked], key=lambda c: (c["type"] != "문항", -c.get("n", 0)))
    show = picked + rest[:max(0, 6 - len(picked))]
    show = sorted(show, key=lambda c: (c["fid"] in done, c["type"] != "문항", -c.get("n", 0)))
    for c in show:
        title, num = friendly(c)
        with theme.card(f"fu-{c['fid']}", border=True):
            U.html(f"<div style='font-size:20px;font-weight:700'>{theme.esc(title)}</div>")
            box_key = c.get("box") or ("미경험|계획 없음" if c.get("source", "").startswith("W-MISMATCH") else None)
            if st.button(num, key=f"fu_ev_{c['fid']}", type="tertiary") and box_key:     # 근거 숫자를 누르면 근거 서랍
                from axagent.study import evidence as E
                from axagent.ui import study_dash as SD

                stt, pur = box_key.split("|")
                card_ = E.box_card(s, sid, m, stt, pur)
                card_["sid"] = sid
                SD.open_card(card_)
            if c["type"] == "문항":
                q = c["question"]
                U.html(f"<div style='font-size:18px;margin-top:8px'>제안 문항 · <b>{theme.esc(q['text'])}</b></div>"
                       f"<div style='font-size:16px;color:#A9A6A8'>{theme.esc(' / '.join(q['options']))}</div>")
            if c["fid"] in done:
                x = done[c["fid"]]
                st.success(f"{x['decision']} · {x['by']}" + (f" · {x['reason']}" if x["reason"] else ""))
            else:
                ag = {a["target"]: a for a in __import__("axagent.study.home", fromlist=["agenda"]).agenda(s, sid, "브랜딩")}.get(f"fu:{c['fid']}")
                if ag:
                    st.caption(f"안건 {ag['no']} · 채택 여부는 회의 뒤 결정 기록에서")
                act, val = U.decision_buttons(f"fu_{c['fid']}", "안건에서 빼기" if ag else "안건화", edit_text=(c.get("question") or {}).get("text", ""))
                if act == "안건화":                    # C-추가31 1-1: ⑤에서도 채택 대신 회의안 안건으로
                    _agenda_fu(s, sid, c)
                    st.rerun()
                elif act == "안건에서 빼기":
                    __import__("axagent.study.home", fromlist=["remove"]).remove(s, sid, f"fu:{c['fid']}", "브랜딩")
                    st.rerun()
                elif act == "보류":
                    P.decide_followup(s, sid, c, "보류", by=_who(), reason=val)
                    st.rerun()
                elif act == "수정" and c["type"] == "문항":
                    P.decide_followup(s, sid, c, "수정", by=_who(), edited={**c["question"], "text": val})
                    st.rerun()
            with st.expander("자세히"):
                st.caption(f"출처 {c['source']} · {c['source_kind']} · {c.get('why', '')} · 작성 {c.get('author', '')}")
                for qq in c.get("quotes", [])[:2]:
                    st.caption(f"“{qq['text']}” {qq['id']}")
                if c["type"] == "문항":
                    st.caption(f"대상 {c['question'].get('audience', '전원')} · 풀 수 있는 판단 보류 {c['resolves']} · 추가로 필요한 응답 {c['need']}명 · "
                               f"설문 길이 최대 {c['length']['max_n']}문항, {c['length']['max_seconds']}초")
                elif c["type"] == "추가 모집":
                    st.caption(f"추가 모집 · 맞는 접점 {c.get('touchpoint')}")
    with st.expander("자세히 · 카드 고른 방법"):
        st.caption(f"④에서 보낸 것 {len(sent)}건 · 카드 {len(show)}장" + ("" if sent else " · 보낸 것이 없어 앞의 여섯 장"))
    nv = s.latest_version(sid)
    if nv and nv["published_at"] is None:
        st.info(f"다음 버전 v{nv['version']} 초안이 있음. ② 검사를 다시 통과해야 공개")
        nav.link("study_draft", "설문 초안 검토와 공개")


def _plans_tab(s, sid: str, d: dict, role: str) -> None:
    import pandas as pd

    m, rep, cfg = d["m"], d["rep"], d["cfg"]
    with st.expander("메시지 후보 고르기", expanded=not any(x.get("status") == "채택" for x in rep["messages"])):
        msgs = rep["messages"]
        pick = st.multiselect("고를 메시지", [x["mid"] for x in msgs], default=[x["mid"] for x in msgs if x.get("status") == "채택"],
                              format_func=lambda i: next(x["text"] for x in msgs if x["mid"] == i), key="pl_msgs")
        if st.button("고른 메시지 저장", key="pl_msgs_go"):
            s.put(sid, "messages", [{**x, "status": "채택" if x["mid"] in pick else "후보"} for x in msgs], by=_who())
            st.rerun()
    ps = U.plan_state(s, sid, d, role)
    plans = ps["plans"]
    with theme.card("pl-filter", border=True):
        c = st.columns(5)
        budget = c[0].number_input("예산 상한(원)", 0, 10**10, int(cfg.get("budget") or 0), step=1_000_000, key="pl_budget")
        finish = c[1].date_input("끝나야 하는 날", value=date.fromisoformat(cfg["campaign_end"]) + __import__("datetime").timedelta(days=7),
                                 key="pl_finish")
        tg = c[2].multiselect("타깃", sorted({p["target"] for p in plans}), key="pl_tg", format_func=lambda t: t.replace("|", " × "))
        pa = c[3].multiselect("참여 방식", sorted({p["participation"] for p in plans if p.get("participation")}), key="pl_pa")
        how = c[4].selectbox("정렬", P.SORTS, key="pl_sort")
    fl = P.sort_plans(P.filter_plans(plans, budget=budget or None, finish_by=finish.isoformat(), targets=tg or None,
                                     participation=pa or None), how)
    from axagent.study import loop as L

    ours = L.results(s, sid)
    for p in fl:
        p["past"] = L.past_note(p, ours)
    _cases(ours)
    st.markdown(f"**조건에 맞는 안 {len(fl)}개** · 전체 {len(plans)}개 · 정렬 순서가 우선순위")
    dec = P.decisions(s, sid)
    if fl:
        top = fl[:3]
        _compare(s, sid, top, dec, m, cfg, budget)
        sens = P.sensitivity(fl, m, cfg, how, ps["over"])
        for x in sens:
            st.caption(f"순위를 바꾸는 가정 · {x['text']}")
        with st.expander(f"나머지 안 더 보기 · {max(0, len(fl) - 3)}개"):
            U.table_html([{"우선순위": p["rank"], "안": p["pid"], "꼬리표": p["origin"], "대상": p["target"].replace("|", " × "),
                           "채널": ", ".join(p["channels"]), "참여 방식": p.get("participation"), "규모": p["scale"],
                           "예산(측정 포함)": U.money(p["cost"]), "근거 점수": p["evidence_score"]} for p in fl[3:]])
        pick = st.selectbox("펼쳐 볼 안", [p["pid"] for p in fl], key="pl_open",
                            format_func=lambda i: next(f"{p['rank']}위 {p['pid']} · {p['participation']} · {p['scale']}" for p in fl if p["pid"] == i))
        p = next(x for x in fl if x["pid"] == pick)
        with theme.card("pl-open", border=True):
            _plan_card(p, dec.get(p["pid"]), small=False)
            if (P.decisions(s, sid).get(p["pid"]) or {}).get("decision") in ("채택", "수정 후 채택"):
                _brief_button(s, sid, p["pid"], "pl")      # C-추가31 1-1: 결정은 회의 뒤 결정 기록에서, 결정된 안은 브리프만
            else:
                st.caption("안건화는 실행안 비교 칸에서 · 결정은 회의 뒤 결정 기록의 회의 결정 넣기에서")
    _assumptions(s, sid, ps["over"], cfg, role)


def _compare(s, sid: str, top: list[dict], dec: dict, m: dict, cfg: dict, budget: int) -> None:
    """실행안 나란히 비교(C-추가25 1-4): 상위 셋을 세 칸에, 줄 순서는 모든 칸에서 같게. 채택하면 ⑥ KPI 계획 잠김."""
    from axagent.study import evidence as E
    from axagent.ui import study_dash as SD

    cols = st.columns(len(top))
    for i, p in enumerate(top):
        stt, pur = (p["target"].split("|") + [""])[:2]
        card_ = E.box_card(s, sid, m, stt, pur)
        state = (dec.get(p["pid"]) or {}).get("decision") or "결정 전"
        with cols[i], st.container(border=True, key=f"plcmp_{p['pid']}"):
            U.html(f"<div style='font-size:20px;font-weight:700'>{p.get('rank', i + 1)}위 · {theme.esc(p.get('participation') or '')}</div>"
                   f"<div style='font-size:16px;color:#A9A6A8'>{theme.esc(state)}</div>")
            rows = [("타깃 고객층", f"{stt} × {pur} " + U.tag(f"근거 {card_['level']}", "근거 부족" if card_["level"] == "부족" else "응답")),
                    ("근거 숫자", f"선물 고려 {pct(card_['p'])} · 응답 {card_['n']:,}명"),
                    ("예상 참여 인원", f"{p['joined']['lo']:,.0f}~{p['joined']['hi']:,.0f}명 " + U.tag("가정")),
                    ("예산", f"{U.money(p['cost'])}(측정 포함)"),
                    ("일정", f"{p['schedule']['start'][5:]}~{p['schedule']['end'][5:]} · 사후 조사 {p['schedule']['post'][5:]}"),
                    ("필요한 응답 수", f"회당 {p['measure']['post_n']:,}명 · 감지 한계 {pp(p['measure']['mde'])}"),
                    ("주요 위험", theme.esc(", ".join(p["risks"][:2]) or "없음"))]
            U.html("".join(f"<div style='margin-top:8px'><div style='font-size:16px;color:#A9A6A8'>{k}</div><div style='font-size:17px'>{v}</div></div>"
                           for k, v in rows))
            if st.button("근거 서랍", key=f"plcmp_ev_{p['pid']}", type="tertiary"):
                card_["sid"] = sid
                SD.open_card(card_)
            if p["pid"] not in dec:
                rk = {"영업 담당자": "영업", "MD": "MD"}.get(p.get("role"), "브랜딩")
                ag = {a["target"]: a for a in __import__("axagent.study.home", fromlist=["agenda"]).agenda(s, sid, rk)}.get(f"plan:{rk}:{p['pid']}")
                if ag:
                    st.caption(f"안건 {ag['no']} · 채택 여부는 회의 뒤 결정 기록에서")
                act, val = U.decision_buttons(f"plcmp_{p['pid']}", "안건에서 빼기" if ag else "안건화")
                if act == "안건화":                    # C-추가31 1-1
                    _agenda_plan(s, sid, p, rk)
                    st.rerun()
                elif act == "안건에서 빼기":
                    __import__("axagent.study.home", fromlist=["remove"]).remove(s, sid, f"plan:{rk}:{p['pid']}", rk)
                    st.rerun()
                elif act == "보류":
                    P.decide(s, sid, p, "보류", by=_who(), reason=val, recheck="다음 주 집계")
                    st.rerun()


def _agenda_fu(s, sid: str, c: dict) -> int:
    """⑤ 후속 질문 카드를 홈과 같은 안건 표에(브랜드 마케팅 안건)."""
    from axagent.study import home as H

    q = c.get("question") or {}
    card = {"kind": "후속 질문", "target": f"fu:{c['fid']}", "role": "브랜딩", "head": "후속 질문 · 안건 후보", "title": H.short_fu(c),
            "line1": q.get("text") or c.get("title", ""), "line2": f"근거 {'보통' if (c.get('n') or 0) < 100 else '강함'} · {c.get('title', '')} · +1문항",
            "level": "보통" if (c.get("n") or 0) < 100 else "강함", "question": q, "fu": c}
    return H.add(s, sid, card)


def _agenda_plan(s, sid: str, p: dict, role: str) -> int:
    """⑤ 실행안 비교 카드를 안건 표에(역할별)."""
    from axagent.study import home as H

    st_, pur = (p["target"].split("|") + [""])[:2]
    card = {"kind": "실행안", "target": f"plan:{role}:{p['pid']}", "role": role, "head": "실행안 · 안건 후보", "title": f"{st_} × {pur} · {p.get('participation') or ''}",
            "line1": f"{p['pid']} · 근거 " + " · ".join(f"{a} {b}" for a, b in (p.get("evidence") or {}).items())[:40],
            "line2": f"예산 {p['cost'] / 1e4:,.0f}만 원", "level": "강함" if all(v == "확인" for v in (p.get("evidence") or {}).values()) else "보통", "plan": p}
    return H.add(s, sid, card)


def _cases(ours: list[dict]) -> None:
    """참고 사례 칸: 우리 캠페인 결과(⑥ 판정)와 과거 캠페인 사례(참고 자료가 있을 때)."""
    from axagent.study import reference as R

    past = [x for x in R.items() if x.get("topic") == "참고 사례"]
    if not ours and not past:
        return
    with st.expander(f"참고 사례 · 우리 캠페인 결과 {len(ours)} · 과거 캠페인 {len(past)}"):
        for r in ours:
            U.html(f"<div style='font-size:.82rem'>{U.tag('우리 캠페인 결과', '응답')} {theme.esc(r.get('pid') or '캠페인 전 대비')} · "
                   f"{theme.esc(r.get('participation') or '')} · <b>{theme.esc(r.get('phrase') or r['verdict'])}</b> {pp(r['diff'])}"
                   f"(구간 {pp(r['lo'])}~{pp(r['hi'])})" + (f" · 매출 증분 {U.money(r['revenue_increment'])}" if r.get("revenue_increment") else "")
                   + (" " + U.tag("가상") if r.get("virtual") else "") + "</div>")
        for x in past:
            U.html(f"<div style='font-size:.78rem;color:#8A9099'>{U.tag('참고 자료')} {theme.esc(x.get('name', ''))} · "
                   f"{theme.esc(x.get('file_label', ''))} {x.get('page', '')}쪽</div>")
        st.caption("점수에는 넣지 않음")


def _plan_card(p: dict, dec: dict | None, small: bool) -> None:
    """실행안 카드: 순위와 한 줄(대상 × 참여 방식), 예산 하나, 기대 효과 하나, 결정 상태. 나머지는 '자세히'."""
    ev = p["evidence"]
    msg = (p.get("message") or {}).get("text", "")
    state = dec["decision"] if dec else "결정 전"
    U.html(f"<div style='font-size:20px;font-weight:700'>{p.get('rank', '')}위 · {theme.esc(p['target'].replace('|', ' × '))} · "
           f"{theme.esc(p.get('participation') or '')}</div>"
           f"<div style='font-size:17px;margin-top:4px'>예산 <b>{U.money(p['cost'])}</b> · 참여 {p['joined']['lo']:,.0f}~{p['joined']['hi']:,.0f}명 "
           f"{U.tag('가정')} {U.tag(state)}</div>"
           f"<div style='font-size:16px;color:#A9A6A8;margin-top:4px'>{theme.esc(p.get('reason') or P.recommend_reason(p))}</div>")
    with st.expander("자세히"):
        U.html(f"<div style='font-size:16px'>안 {theme.esc(p['pid'])} · {theme.esc(p['origin'])} · 메시지 {theme.esc(msg)}<br>"
               f"채널 {theme.esc(', '.join(p['channels']))} · 규모 {p['scale']} · 측정 비용 {U.money(p['measure_cost'])} 포함<br>"
               f"일정 {p['schedule']['start'][5:]}~{p['schedule']['end'][5:]}, 사후 조사 {p['schedule']['post'][5:]}<br>"
               f"예상 노출 {p['reach']['lo'] / 1e4:,.0f}만~{p['reach']['hi'] / 1e4:,.0f}만<br>"
               f"기대 매출 {(U.money(p['revenue']['lo']) + '~' + U.money(p['revenue']['hi'])) if p.get('revenue') else '판매 자료 연결 시'}"
               + (" " + U.tag("가상") if p.get("revenue_source") == "가상 판매 자료" else "") + "<br>"
               + " · ".join(f"{theme.esc(k)} {theme.esc(v)}" for k, v in ev.items()) + "<br>"
               f"측정 · 사후 {p['measure']['post_n']}명, 감지 가능한 최소 변화 {pp(p['measure']['mde'])}"
               + (f"<br>위험 · {theme.esc(', '.join(p['risks']))}" if p["risks"] else "")
               + (f"<br>추천 이유 작성 {theme.esc(p.get('reason_model') or '규칙')}" if True else "") + "</div>")
        if p.get("past"):
            st.caption(f"{p['past']} · 점수에는 넣지 않음")
        if p.get("inspire"):
            x = p["inspire"]
            st.caption(f"한 줄 추천 · {x['text']} “{theme.clip(x['quote'], 40)}” {x['quote_id']}")
        if not small:
            U.html(U.flow_html(p["flow"], big=True))


def _decide(s, sid: str, p: dict, m: dict, cfg: dict, budget: int) -> None:
    st.markdown("**결정**")
    c = st.columns(4)
    choice = c[0].radio("결정", P.DECISIONS, key=f"dc_{p['pid']}", horizontal=False)
    newmsg = c[1].text_input("메시지 고치기", value=(p.get("message") or {}).get("text", ""), key=f"dm_{p['pid']}")
    comps = [x["name"] for x in A.components(cfg["business"]) if x["kind"] == "채널"]
    chans = c[1].multiselect("채널", comps, default=p["channels"], key=f"dch_{p['pid']}")
    scale = c[2].selectbox("예산 규모", P.SCALES, index=P.SCALES.index(p["scale"]), key=f"dsc_{p['pid']}")
    reason = c[2].text_input("이유", key=f"dr_{p['pid']}")
    recheck = c[3].text_input("다시 볼 조건(보류)", key=f"drc_{p['pid']}")
    for w in P.warnings_of(p):
        st.warning(w)
    if c[3].button("결정 저장", type="primary", key=f"dgo_{p['pid']}"):
        plan = p
        if choice == "수정 후 채택":
            plan = P.modify(p, m, cfg, message_text=newmsg, add=[x for x in chans if x not in p["channels"]],
                            remove=[x for x in p["channels"] if x not in chans], scale=scale,
                            over=s.get_art(sid, "assumption_override") or {})
            if plan.get("message_problems"):
                st.error("메시지 검사 · " + ", ".join(plan["message_problems"]))
                return
        try:
            r = P.decide(s, sid, plan, choice, by=_who(), reason=reason, recheck=recheck, ai_plan=p, budget=budget or None)
        except ValueError as e:
            st.warning(str(e))
            return
        if not r["ok"]:
            st.error(" / ".join(r["problems"]))
        else:
            st.success(f"{choice} 저장" + (" · KPI 계획 잠금" if r["record"].get("kpi") else ""))
            st.rerun()
    if dec_ := P.decisions(s, sid).get(p["pid"]):
        if dec_["decision"] in ("채택", "수정 후 채택"):
            _brief_button(s, sid, p["pid"], "pl")


def _assumptions(s, sid: str, over: dict, cfg: dict, role: str) -> None:
    import pandas as pd

    with st.expander("가정값 표 · 바꾸면 모든 안을 다시 계산"):
        rows = []
        for c in A.components(cfg["business"], role):
            rows.append({"항목": f"단가:{c['name']}", "값": over.get(f"단가:{c['name']}", c["unit_cost"]), "단위": c["unit_label"],
                         "출처": c["source"]})
            if c["rate"] is not None:
                rows.append({"항목": f"참여율:{c['name']}", "값": over.get(f"참여율:{c['name']}", c["rate"]), "단위": "%(노출 대비)",
                             "출처": c["source"]})
        from axagent.study import sales as SL

        sv = SL.assumption_values(cfg)
        for k, v in A.assumptions().items():
            val = over.get(k, v["value"])
            src = v["source"]
            if val is None and k in sv:
                val, src = sv[k], SL.SOURCE
            rows.append({"항목": k, "값": val, "단위": v["unit"], "출처": src})
        df = st.data_editor(pd.DataFrame(rows), hide_index=True, disabled=["항목", "단위", "출처"], key="pl_assume")
        if st.button("가정값 저장", key="pl_assume_go"):
            new = {}
            for _, r in df.iterrows():
                try:
                    v = None if pd.isna(r["값"]) or r["값"] == "" else float(r["값"])
                except (TypeError, ValueError):
                    v = None
                new[r["항목"]] = v
            s.put(sid, "assumption_override", new, by=_who())
            st.rerun()
        st.caption("모든 값은 가정. 객단가와 구매 전환율을 넣으면 기대 매출 범위가 생김")


def _brief_button(s, sid: str, pid: str, where: str) -> None:
    from axagent.study import pdf as PDF

    if not PDF.available():
        return
    if st.button(f"캠페인 브리프 {pid} 만들기", key=f"brief_make_{where}_{pid}"):
        st.session_state[f"brief_{pid}"] = PDF.brief_pdf(s, sid, pid, llm=U.study_llm())
    if st.session_state.get(f"brief_{pid}"):
        st.download_button(f"캠페인 브리프 {pid} 내려받기", st.session_state[f"brief_{pid}"], file_name=f"캠페인브리프_{pid}.pdf",
                           mime="application/pdf", key=f"brief_dl_{where}_{pid}")


def _record_result(s, sid: str, cards: list[dict], res: dict, d: dict) -> None:
    """5장 순환의 끝: 판정이 나오면 '우리 캠페인 결과'로 기록(채택안, 판정, 구간, 매출 증분이 있으면 그것). 같은 내용이면 다시 쓰지 않음."""
    from axagent.study import loop as L

    L.record(s, sid, cards, res, d["m"])


# =========================================================================== ⑥ 실행 후 지표
def _sales_kpi_table() -> None:
    """C-추가20 7장: 판매 KPI 비포·애프터(가상). 시연 기본(감지 한계 1.5배)과 미리보기(0.5배)."""
    import pandas as pd

    from axagent.study import sales as SL

    with theme.card("kpi-sales-ba", border=True):
        st.subheader("판매 KPI 비포·애프터", anchor=False)
        mode = st.radio("효과 크기", ["시연 기본(효과 그대로)", "미리보기(효과 절반)"], horizontal=True, key="sales_ba_mode")
        t = SL.kpi_table(SL.DEMO_MULT if mode.startswith("시연") else SL.PREVIEW_MULT)
        if not t["available"]:
            st.caption("판매 근거 값 없음(docs/assets/study/sales_basis.json)")
            return

        def f(k: str, v: float) -> str:
            return f"{v:,.0f}원" if k == "객단가" else (U.money(v) if k == "매출" else pct(v, 2))

        head = ["KPI", "캠페인 접점 전", "캠페인 접점 후", "비교 접점 전", "비교 접점 후", "순변화", "95% 신뢰구간", "판정"]
        colv = {"상승": "#F0443A", "하락": "#4C8DFF"}
        rows_html = "".join(
            f"<tr><td>{r['kpi']}</td><td>{f(r['kpi'], r['campaign_before'])}</td><td>{f(r['kpi'], r['campaign_after'])}</td>"
            f"<td>{f(r['kpi'], r['compare_before'])}</td><td>{f(r['kpi'], r['compare_after'])}</td><td>"
            + (f"{r['did_pp'] * 100:+.1f}%p ({r['did'] * 100:+.1f}%)" if r.get("did_pp") is not None else f"{r['did'] * 100:+.1f}%") + "</td>"
            f"<td>{r['lo'] * 100:+.1f}% ~ {r['hi'] * 100:+.1f}%</td><td style='color:{colv.get(r['verdict'], '#A9A6A8')};font-weight:700'>{r['verdict']}</td></tr>"
            for r in t["rows"])
        U.html("<table style='width:100%;border-collapse:collapse;font-size:17px'><tr>" + "".join(
            f"<th style='text-align:left;color:#A9A6A8;font-weight:500;padding:8px;border-bottom:1px solid #3A3234'>{h}</th>" for h in head)
               + "</tr>" + rows_html.replace("<td>", "<td style='padding:8px;border-bottom:1px solid #262122'>") + "</table>")
        U.html(U.tags("가상") + f" <span style='font-size:16px;color:#A9A6A8'>{theme.esc(t['label'])} · 주평균, 캠페인 전 "
               f"{t['weeks']['before']}주와 중 {t['weeks']['during']}주</span>")
        with st.expander("자세히"):
            st.caption(f"순변화는 변화율의 이중 차이 · 판정 · {SL.RULE} · 감지 한계 "
                       + ", ".join(f"{k} {v * 100:.1f}%" for k, v in t["detection_limits"].items()))
        with st.expander("근거(가상 판매 자료 절)"):
            U.table_html([{"값": i["key"], "가상 값": i["value"], "종류": i["kind"], "근거": i["source"], "계산식": i["formula"],
                           "바뀌면 달라지는 것": i["affects"]} for i in SL.basis_items()])


def decisions_table(sid: str | None, limit: int | None = None) -> None:
    from axagent.study import decisions as R

    rows = R.decisions(sid, limit=limit)
    if not rows:
        st.caption("결정 기록 없음")
        return
    U.table_html([{"시각": time.strftime("%m/%d %H:%M", time.localtime(r["at"] or 0)), "화면": r["screen"], "대상": r["target"],
                   "결정": r["decision"], "이유": r["reason"], "근거 강도": r["level"],
                   "수정 전후": (f"{r['before']} · {r['after']}" if r["after"] else "")} for r in rows])


def decisions_page() -> None:
    """결정 기록(C-추가25 1-5): 모든 화면의 채택·수정·보류가 한 표에."""
    s = U.ss()
    sid = U.head("결정 기록", s, "decisions")
    _meeting_input(s, sid)
    decisions_table(sid)


def _meeting_input(s, sid: str | None) -> None:
    """C-추가26 M-4: 회의 결정 넣기. 안건마다 결정, 담당, 기한, 메모. 넣으면 결정 기록에 '회의 결정'으로 남고 안건은 닫힘."""
    if not sid:
        return
    from axagent.study import home as H
    from axagent.study import decisions as R

    ags = H.agenda(s, sid)
    if not ags:
        return
    with st.expander(f"회의 결정 넣기 · 안건 {len(ags)}개", expanded=False):
        for a in ags:
            opts = ["채택", "수정 후 채택", "보류"] if a["kind"] == "실행안" else ["다음 회차 반영", "수정 후 반영", "보류"]
            c1, c2, c3, c4 = st.columns([2.4, 1.4, 1, 1])
            c1.markdown(f"<div style='font-size:16px;padding-top:8px'>{H.ROLE_LABEL.get(a['role'], a['role'])} 안건 {a['no']} · "
                        f"{theme.esc(a['edited'] or a['title'])}</div>", unsafe_allow_html=True)
            dec = c2.selectbox("결정", opts, key=f"mt_d_{a['target']}_{a['role']}", label_visibility="collapsed")
            who = c3.text_input("담당", key=f"mt_w_{a['target']}_{a['role']}", placeholder="담당", label_visibility="collapsed")
            due = c4.text_input("기한", key=f"mt_t_{a['target']}_{a['role']}", placeholder="기한", label_visibility="collapsed")
            memo = st.text_input("메모", key=f"mt_m_{a['target']}_{a['role']}", placeholder="메모", label_visibility="collapsed")
            if st.button("회의 결정 넣기", key=f"mt_b_{a['target']}_{a['role']}"):
                R.log_decision(sid, "회의 결정", a["edited"] or a["title"], dec, reason=" · ".join(x for x in (f"담당 {who}" if who else "",
                                                                                                               f"기한 {due}" if due else "", memo) if x))
                s.db.execute("UPDATE study_agenda SET status='결정' WHERE study_id=? AND target=? AND role=?", (sid, a["target"], a["role"]))
                s.db.commit() if hasattr(s.db, "commit") else None
                st.rerun()


def kpi_page() -> None:
    s = U.ss()
    sid = U.head("실행 후 지표", s, "kpi")
    if not sid:
        st.info("조사가 없음")
        return
    cards = K.plans(s, sid)
    post = K.post_wave(s, sid)
    if post:
        d = U.state(s, sid)
        with theme.card("kpi-post", border=True):
            base_live = d["m"]["metrics"]["recall"]
            res = K.official(cards[0] if cards else None, post, base_live)
            b = res["baseline"]
            from axagent.study import dash as DS

            _word, kind = DS.judge_text(b["num"], b["den"], post["num"], post["den"])
            col = {"red": "#F0443A", "blue": "#4C8DFF"}.get(kind, "#A9A6A8")
            ph = res["phrase"].replace("캠페인 전후 ", "")
            big_, _, rest_ = ph.partition(" · ")
            U.html(f"<div style='font-size:34px;font-weight:800;color:{col}'>최초 상기 캠페인 전후 {theme.esc(big_)}</div>"
                   + (f"<div style='font-size:20px;color:#A9A6A8'>{theme.esc(rest_)}</div>" if rest_ else "") +
                   f"<div style='font-size:18px;margin-top:6px'>캠페인 전 {pct(b['p'])}, 캠페인 후 {pct(post['p'])} · 차이 {pp(res['diff'])} "
                   f"(95% 구간 {pp(res['lo'])} ~ {pp(res['hi'])}) {U.tag('가상') if post['virtual'] else ''}</div>")
            if st.button(f"근거 · 캠페인 전 {b['den']:,}명, 캠페인 후 {post['den']:,}명", key="kpi_ev", type="tertiary"):
                from axagent.study import evidence as E
                from axagent.ui import study_dash as SD

                card_ = E.metric_card(s, sid, d["m"], "recall", "인스탁스 최초 상기 · 캠페인 후",
                                      {"p": post["p"], "lo": post["lo"], "hi": post["hi"], "num": post["num"], "den": post["den"]})
                card_["sid"] = sid
                SD.open_card(card_)
            with st.expander("자세히"):
                st.caption(f"기준선 {b['num']}/{b['den']} · 사후 {post['num']}/{post['den']}, {' ~ '.join(post['dates'])} · {K.RULE} · 기준선은 "
                           + ("잠긴 KPI 계획 값" if cards else "이번 주 비노출 응답(KPI 계획 전)") + " · 같은 고정 문항, 같은 버전, 외부 모집(비노출)")
            _record_result(s, sid, cards, res, d)
    if not cards:
        st.info("결정된 실행안이 없음. 회의 뒤 결정 기록에서 정하면 KPI 계획이 잠김")
    sd = U.state(s, sid)["m"].get("sales_data") if s.get(sid)["config"].get("sales_link") else None
    if s.get(sid)["config"].get("sales_link"):
        _sales_kpi_table()
    if sd:
        inc = sd["increment"]
        with theme.card("kpi-sales", border=True):
            st.subheader("매출 증분(가상 판매 자료)", anchor=False)
            U.html(f"{U.tags('가상', '코드 계산')} 캠페인 접점과 비교 접점의 주평균 매출 변화 차이 · 주당 {U.money(inc['weekly'])}, "
                   f"캠페인 {inc['weeks']}주 합 {U.money(inc['total'])}<br><span style='font-size:.76rem;color:#6F757D'>{theme.esc(inc['note'])} · "
                   f"캠페인 접점 {U.money(inc['campaign_before'])} → {U.money(inc['campaign_during'])}, 비교 접점 {U.money(inc['compare_before'])} → "
                   f"{U.money(inc['compare_during'])}</span>".replace(" → ", ", 캠페인 중 "))
    for c in cards:
        with theme.card(f"kpi-{c['pid']}", border=True):
            sm = K.summary(c)
            U.html(f"<b>{theme.esc(c['pid'])} · {theme.esc(c['metric'])}</b> {U.tag('코드 계산')}<br>"
                       f"<span style='font-size:.85rem'>기준선(이번 주) {theme.esc(sm['baseline'])}<br>"
                       f"캠페인 후 조사 {theme.esc(c['post_day'])}, 회당 {c['post_n']:,}명, 측정 비용 {U.money(c['measure_cost'])}<br>"
                       f"판정 기준 · {theme.esc(c['rule'])}<br>{theme.esc(sm['mde'])}<br>"
                       f"잠금 {time.strftime('%m/%d %H:%M', time.localtime(c['locked_at'] or 0))} · 지문 {theme.esc(c['fingerprint'])} · "
                       f"계획 버전 {c['version']}</span>")
            if c.get("flow"):
                U.html(U.flow_html(c["flow"], big=False))
            st.caption("보조 지표 · " + ", ".join(c["secondary"]) + " · 매출은 " + c["sales"])
            import pandas as pd

            outs = s.get_art(sid, f"kpi_out:{c['pid']}") or c["outputs"]
            df = st.data_editor(pd.DataFrame([{"산출 지표": k, "목표": v.get("target") or "", "실제": v.get("actual") or "", "출처": v.get("source") or ""}
                                              for k, v in outs.items()]), hide_index=True, key=f"kout_{c['pid']}", disabled=["산출 지표"])
            if st.button("산출 지표 저장", key=f"kout_go_{c['pid']}"):
                s.put(sid, f"kpi_out:{c['pid']}", {r["산출 지표"]: {"target": r["목표"], "actual": r["실제"], "source": r["출처"]}
                                                   for _, r in df.iterrows()}, by=_who())
            _brief_button(s, sid, c["pid"], "kpi")
            st.markdown("**가상 사후 응답 미리보기**")
            for pv in K.preview(c):
                U.html(f"{U.tag('가상')} {theme.esc(pv['label'])} · {theme.esc(pv['text'])}")
    if post:
        from axagent.study import loop as L

        sug = L.suggestions(s, sid)
        st.caption("문항 기록 · " + (", ".join(f"{k} {v}" for k, v in sug.items()) if sug else "기타 20% 넘는 문항 없음"))
        if st.button("다음 조사 초안 만들기", type="primary", key="kpi_next"):
            r = L.next_draft(s, sid, U.state(s, sid)["m"], llm=U.study_llm(), post=post)
            st.session_state["study_id"] = r["study_id"]
            st.success(f"다음 조사 초안 {r['study_id']} · {r['method']}")
            nav.link("study_draft", "설문 초안 검토와 공개")
    st.markdown("<div class='dsh-pt' style='margin-top:12px'>최근 결정</div>", unsafe_allow_html=True)
    decisions_table(sid, limit=3)
    if cards and st.button("캠페인 후 조사 링크 만들기(같은 고정 문항과 같은 버전)", key="kpi_post"):
        r = K.post_link(s, sid, respond_base())
        for ch, url in r["links"].items():
            st.code(url, language=None)
