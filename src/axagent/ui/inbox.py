"""승인함. 승인을 기다리는 일을 모으고, 판단마다 이유, 근거, 확신을 보인 뒤 사람이 승인하거나 반려한다."""

from __future__ import annotations

import hashlib

import pandas as pd
import streamlit as st

from axagent.decide.evidence import drop_evidence_ids
from axagent.decide.review import rejected_text
from axagent.ingest.standard import TABLES
from axagent.review.cards import ApprovalCard, Judgment
from axagent.ui import data, shell, theme

ALL = "전체 보기"
NO_CAUSE = "없음"


def _user() -> str:
    return (st.session_state.get("user_name") or "담당자").strip() or "담당자"


def _flash(msg: str) -> None:
    st.session_state["flash"] = msg


def render() -> None:
    store = data.open_store()
    shell.header(store, "승인함")
    st.caption("AI와 규칙이 낸 제안을 담당자가 근거를 보고 결정합니다. 승인하면 다음 단계가 이어서 진행됩니다.")
    if msg := st.session_state.pop("flash", None):
        st.success(msg)
    role = st.session_state.get("user_role", ALL)
    items = data.inbox_items(store, None if role == ALL else role)
    watch(None if role == ALL else role, [it["approval_id"] for it in items])
    style_checks(store)
    auto_applied(store)
    if not items:
        st.info("승인을 기다리는 일이 없습니다." + ("" if role == ALL else f" ({role} 몫 기준)"))
        return
    left, right = st.columns([1, 3], gap="medium")
    with left, theme.card("inbox-list"):
        st.markdown(f"**기다리는 일 {len(items)}건**")
        # 선택지는 승인 ID로 둔다. 목록 순서나 기다린 시간이 바뀌어도 고른 항목이 그대로 남게 하려는 것
        by_id = {it["approval_id"]: it for it in items}
        labels, names = {}, data.run_labels()
        for it in items:
            check = f" · 확인 필요 {it['needs_check']}" if it["needs_check"] else ""
            labels[it["approval_id"]] = f"{it['title']}  \n{it['approver']}{check}  \n{data.run_label(it['run_id'], names)}"
        chosen = st.radio("기다리는 일", list(by_id), format_func=lambda k: labels[k], key="inbox_choice",
                          label_visibility="collapsed")
    with right, theme.card("inbox-item"):
        show_item(store, by_id.get(chosen) or items[0])


def style_checks(store) -> None:
    """처방 카드 중 다시 써도 문체 검사에 걸린 것. 승인할 일은 아니라 읽기 전용으로 위에 알린다."""
    rows, review_rows = [], []
    for r in store.list_runs(20):
        for c in store.get(r["run_id"], "rx_cards") or []:
            if (c.get("style") or {}).get("status") == "문체 확인 필요":
                rows.append(f"{data.run_label(r['run_id'])} · {c['target']} · {'; '.join(c.get('checks') or [])[:160]}")
            if (c.get("review") or {}).get("status") == "확인 필요":
                why = ("; ".join(c.get("checks") or [])[-160:] if c["review"].get("not_reviewed")   # 검토 안 됨은 저장된 사유
                       else rejected_text(c["review"])[:200])
                review_rows.append(f"{data.run_label(r['run_id'])} · {c['target']} · {why}")
    # 34부: 문체 지적(콜론 같은 문장 꼴)은 승인함에 올리지 않고 회차 진행판의 처방 카드 쪽에만 둔다(rows는 세기만)
    if review_rows:
        st.warning("검토가 끝까지 반려해 사람이 확인해야 하는 처방 카드 " + f"{len(review_rows)}장 (확인 필요). "
                   "회차 진행판에서 반려 사유와 수정 전후 카드를 확인하세요.\n\n"
                   + "\n".join(f"- {x}" for x in review_rows[:10]))


def show_item(store, it: dict) -> None:
    card: ApprovalCard | None = it["card"]
    run_id = it["run_id"]
    store.open_card(it["approval_id"], run_id, it.get("step"), it.get("approver"))   # 처음 연 때만 남는다
    rv = data.revealer(store, run_id)
    if card is None:
        st.subheader(it["title"])
        st.code(it["summary"])
        decision(store, it, None, None)
        return
    st.subheader(card.title)
    st.caption(f"{data.run_label(run_id)} · 담당 {card.approver} · {it['waited']}")
    by_ai = any(j.proposed_by == "AI" for j in card.judgments)
    st.info(("AI 제안입니다." if by_ai else "규칙 판정 제안입니다.") + " 결정은 담당자가 합니다.")
    st.write(data.revealer(store, run_id).text(card.headline))      # 34부: 코드 옆 이름(화면만)
    if card.metrics:
        for col, m in zip(st.columns(len(card.metrics)), card.metrics):
            if len(str(m.value)) <= 10:
                col.metric(m.label, m.value)
            else:                                   # 긴 값(범위 등)은 잘리지 않게 작은 글자로 줄바꿈(31부)
                with col:
                    theme.html(f"<div style='font-size:14px;color:{theme.COLORS['ink']}'>{theme.esc(m.label)}</div>"
                               f"<div style='font-size:24px;line-height:1.25;color:{theme.COLORS['ink']};word-break:keep-all'>"
                               f"{theme.esc(m.value)}</div>")
    if card.warnings:
        with st.expander(f"알림 {len(card.warnings)}건", expanded=False):
            for w in card.warnings:
                st.markdown(f"- {rv.text(w)}")
    if card.assumptions:
        st.markdown("**가정이 든 숫자**")
        st.dataframe(pd.DataFrame([{"항목": a.name, "값": a.value, "범위": a.range, "가정": a.assumption,
                                    "출처": a.source} for a in card.assumptions]), hide_index=True)
    blocked = None
    if card.kind == "mapping":
        blocked = mapping_section(store, run_id, card, rv)
    elif card.kind == "cause_coding":
        blocked = cause_section(store, run_id, card, rv)
    elif card.kind == "knowledge":
        blocked = knowledge_section(store, run_id, card, rv)
    elif card.kind == "questionnaire":
        questionnaire_section(store, run_id, card, rv, it["approval_id"])
    elif card.kind == "actionplan":
        blocked = actionplan_section(store, run_id, card, rv, it["approval_id"])
        breakthrough_section(store, run_id)
        brief_downloads(store, run_id)
    elif card.kind == "interview":
        interview_section(store, run_id, rv)
    else:
        judgments_table(card.judgments, rv)
    with st.expander("요약 글 보기"):
        st.code(it["summary"])
    decision(store, it, card, blocked)


@st.fragment(run_every=5)
def watch(role: str | None, shown: list[int]) -> None:
    """뒤에서 돌던 작업자가 끝나 내 몫의 승인이 새로 생기면 화면 전체를 새로 그린다."""
    store = data.open_store()
    now = {a["id"] for a in store.pending_approvals() if not role or not a.get("approver") or a["approver"] == role}
    running = [r for r in store.list_runs(50) if r["status"] == "running"]
    if running:
        st.caption(f"진행 중인 실행 {len(running)}개. 끝나면 목록이 저절로 바뀝니다.")
    if now - set(shown):
        st.rerun(scope="app")
    if st.button("새로고침", key="inbox_refresh"):
        st.rerun(scope="app")


# --------------------------------------------------------------------------- 공통 표


def _evidence(j: Judgment, rv) -> str:
    return " / ".join(f"{e.label}: {rv.text(e.value)}" for e in j.evidence)


def field_label(v: str) -> str:
    """34부: 열 매핑 제안의 표준 칸 이름(customer_code) 옆에 한국어 이름. 다른 제안은 그대로."""
    labels = {f.name: f.label for t in TABLES.values() for f in t.fields}
    tables = {t.name: t.label for t in TABLES.values()}
    key = str(v or "").strip()
    if key in labels:
        return f"{labels[key]} ({key})"
    return f"{tables[key]} ({key})" if key in tables else v


def judgments_table(js: list[Judgment], rv) -> None:
    rows = [{"확인 필요": "●" if j.needs_check else "", "판단 대상": rv.text(j.subject), "제안": field_label(rv.text(j.proposal)),
             "제안자": j.proposed_by, "이유": rv.text(j.reason), "확신": j.confidence, "확신 기준": j.confidence_basis,
             "근거": _evidence(j, rv)} for j in sorted(js, key=lambda j: not j.needs_check)]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


# --------------------------------------------------------------------------- 매핑


def mapping_section(store, run_id: str, card: ApprovalCard, rv) -> str | None:
    from axagent.ingest.mapping import JOIN_OK, ROUND_BY, join_stats

    m, summaries, issues = data.mapping_state(store, run_id)
    sums = {s.source_id: s for s in summaries}
    judg = {j.key: j for j in card.judgments}
    extras = store.get(run_id, "mapping_extras") or {}
    pending = {x["source_id"]: x for x in extras.get("pending") or []}
    raw = data.raw_tables(store, run_id)
    all_cols = sorted({c.column for x in summaries for c in x.columns})
    reads = extras.get("read_summary") or []
    if reads:                                  # 11/21 다: 파일마다 읽기 요약을 맨 위에
        st.markdown("**파일 읽기 요약**")
        st.dataframe(pd.DataFrame([{
            "파일": r["file"], "상태": r["status"], "읽은 행": r["rows"], "열": r["cols"],
            "시트": r["sheets"] if r.get("sheets") else "", "쪽": r["pages"] if r.get("pages") else "", "경고": r["warnings"],
            "경고 내용": rv.text("; ".join(r.get("notes") or []))} for r in reads]), hide_index=True, width="stretch")
    dups = extras.get("duplicates") or []
    if dups:                                   # 규모 시험: 같은 내용 파일(한 번만 씀). 되돌리면 둘 다 쓴다
        keep = set(extras.get("use_duplicates") or [])
        with st.container(border=True):
            st.markdown(f"**같은 내용 파일 {len(dups)}개** — 표는 매핑한 행이 거의 모두 겹치면, 문서는 본문이 같거나 거의 같으면 "
                        "한 번만 씁니다(원본은 모두 보관). 두 번 써야 하는 파일은 아래에서 골라 저장하세요.")
            st.dataframe(pd.DataFrame([{
                "파일": d["file"], "같은 파일": d["same_as"], "종류": d["kind"] + (f"({d['target']})" if d.get("target") else ""),
                "겹침": f"{(d.get('overlap') or d.get('similarity') or 0) * 100:.1f}%",
                "처리": "둘 다 씀(되돌림)" if d["file"] in keep else "한 번만 씀"} for d in dups]), hide_index=True, width="stretch")
            files = sorted({d["file"] for d in dups})
            pick = st.multiselect("둘 다 쓸 파일(되돌리기)", files, default=[f for f in files if f in keep], key=f"dupkeep:{run_id}")
            if st.button("같은 내용 처리 저장", key=f"dupkeep_save:{run_id}"):
                data.save_use_duplicates(store, run_id, pick, _user())
                _flash(f"같은 내용 처리를 저장했습니다(둘 다 쓸 파일 {len(pick)}개). 승인하면 표준 표와 지식 추출에 반영됩니다.")
                st.rerun()
    st.markdown("**열 매핑** — 칸을 고친 뒤 '고친 매핑 저장'을 누르세요. 저장할 때 검사합니다.")
    asks = [j for j in card.judgments if j.needs_check]
    if asks:                                   # 확인 필요를 한곳에(4부: 버린 표, 고객 코드 점검, 기본 유형, 낮은 키 일치율)
        st.warning("확인 필요 " + str(len(asks)) + "건\n\n" + "\n".join(
            f"- {rv.text(j.subject)} ({j.group}): {rv.text(j.proposal)} · {rv.text(j.confidence_basis)}" for j in asks))
    need = {j.group for j in asks}
    cands = extras.get("account_candidates") or []
    if cands:                                   # 11/21 나: 고객 코드가 붙지 않은 표가 있으면 거래처 코드 후보
        with st.container(border=True):
            st.markdown("**거래처 코드 후보** — 고객 코드가 붙지 않은 표가 있습니다. 거래처 코드 열을 고르면 그 표는 이 열을 고객 코드로 "
                        "쓰고, 다른 표는 공통 키로 이어 가져옵니다(고객 코드가 없는 표끼리도).")
            st.dataframe(pd.DataFrame([{
                "표": c["table"], "열": c["column"], "값 종류": f"{c['distinct']} / {c['rows']}행 ({c['share'] * 100:.0f}%)",
                "여러 번 나온 값": f"{c['repeat'] * 100:.0f}%",
                "다른 표와 겹침": ", ".join(f"{o['table']}의 {o['column']} {o['overlap'] * 100:.0f}%" for o in c["overlaps"]) or "없음"}
                for c in cands]), hide_index=True, width="stretch")
            pick = st.selectbox("거래처 코드로 쓸 열", range(len(cands)), key=f"acct:{run_id}",
                                format_func=lambda i: f"{cands[i]['table']} · {cands[i]['column']}")
            if st.button("이 열을 거래처 코드로", key=f"acct_go:{run_id}"):
                done = data.choose_account_code(store, run_id, cands[pick]["table"], cands[pick]["column"], _user())
                _flash("거래처 코드를 정했습니다. " + " ".join(done))
                st.rerun()
    if (ch := extras.get("account_choice")):
        st.caption(f"거래처 코드: {ch['table']}의 '{ch['column']}' ({ch['by']}가 고름). " + " ".join(ch.get("notes") or []))
    tables = list(TABLES)
    edits = {}
    for n, t in enumerate(m.tables):
        s = sums.get(t.source_id)
        errs = issues.get(t.source_id, [])
        label = TABLES[t.target_table].label if t.target_table in TABLES else "쓰지 않음"
        if t.source_id in pending and not t.target_table:
            label = "확인 필요 (고객 코드 없음)"
        head = f"{t.source_id} → {label}"
        # 편집 칸 키에 이 표 매핑의 지문을 넣는다. 거래처 코드 고르기나 저장으로 매핑이 바뀌면 칸이 새 값으로 다시 그려진다
        # (키가 같으면 Streamlit이 클릭 때의 옛 값을 되살려, 저장하면 고른 것이 되돌아갔다. 11/21 나)
        wk = f"{run_id}:{t.source_id}:{hashlib.sha1(t.model_dump_json().encode()).hexdigest()[:8]}"
        with st.expander(head + ("  · 검사에 걸림" if errs else "") + ("  · 확인 필요" if t.source_id in need else ""),
                         expanded=bool(errs) or n == 0 or t.source_id in need):
            tj = judg.get(t.source_id)
            if tj:
                st.caption(f"{tj.proposed_by} 제안 이유: {tj.reason}")
            lost = [d for d in extras.get("dropped") or [] if d["source_id"] == t.source_id]
            if lost:                           # 11/21 나: 모델 제안 중 검사에 걸린 칸만 버림
                st.info("AI 제안 중 검사에 걸려 버린 칸(나머지는 살림): " + "; ".join(
                    f"{d['kind']} {d['item']} — {rv.text(d['reason'])}" for d in lost))
            if (pd_ := pending.get(t.source_id)) and not t.target_table:
                st.warning("[확인 필요] " + pd_["why"] + ". 쓸 만한 열: " + ", ".join(f"{c}({k})" for c, k in pd_["useful"][:6])
                           + ". 이을 수 있는 열: " + (", ".join(
                               f"{x['column']} ↔ {x['table']}의 {x['other_column']} (값 겹침 {x['overlap'] * 100:.0f}%)"
                               for x in pd_["links"]) or "없음") + ". 표 종류와 고객 코드(또는 아래 표 잇기)를 정하면 씁니다.")
            opts = [""] + tables
            target = st.selectbox("표 종류", opts, index=opts.index(t.target_table or ""),
                                  format_func=lambda x: f"{TABLES[x].label} ({x})" if x else "쓰지 않음",
                                  key=f"tt:{wk}")
            assigned = {a.column: a.target for a in t.columns}
            fields = data.field_options(target)
            rows = []
            for c in (s.columns if s else []):
                j = judg.get(f"{t.source_id}::{c.column}")
                cur = assigned.get(c.column, "")
                fspec = TABLES[target].field(cur) if target in TABLES and cur in fields and cur else None
                rows.append({"원본 열": c.column, "칸": cur if cur in fields else "",
                             "칸 이름": getattr(fspec, "label", "") or "",      # 34부: 영어 칸 이름 옆에 한국어 이름
                             "확신": j.confidence if j else "", "이유": rv.text(j.reason) if j else "",
                             "값 예시(가린 값)": rv.text(", ".join(c.examples[:3]))})
            edited = st.data_editor(
                pd.DataFrame(rows), hide_index=True, width="stretch", key=f"ed:{wk}",
                column_config={"칸": st.column_config.SelectboxColumn("칸", options=fields)},
                disabled=["원본 열", "칸 이름", "확신", "이유", "값 예시(가린 값)"])
            qcols = st.multiselect("가로형 문항 열", [c.column for c in (s.columns if s else [])],
                                   default=t.question_columns, key=f"q:{wk}")
            const = st.data_editor(
                pd.DataFrame([{"칸": k.target, "값": str(k.value)} for k in t.constants], columns=["칸", "값"]),
                num_rows="dynamic", hide_index=True, key=f"c:{wk}",
                column_config={"칸": st.column_config.SelectboxColumn("상수로 채울 칸", options=fields)})
            others = [x.source_id for x in summaries if x.source_id != t.source_id]
            jrows = [{"칸": j.target, "이 표 키 열": j.key_column, "가져올 표": j.from_table, "그 표 키 열": j.from_key,
                      "가져올 값 열": j.from_value} for j in t.joins or []]
            st.caption("표 잇기(한 단계): 이 표에 없는 칸을 다른 표에서 공통 키가 같은 행의 값으로 채웁니다. 한 키에 값이 여럿이면 "
                       "가장 많이 나온 값(같으면 먼저 나온 값). 이어진 비율은 코드가 셉니다")
            jed = st.data_editor(
                pd.DataFrame(jrows, columns=["칸", "이 표 키 열", "가져올 표", "그 표 키 열", "가져올 값 열"]),
                num_rows="dynamic", hide_index=True, key=f"j:{wk}",
                column_config={"칸": st.column_config.SelectboxColumn("칸", options=fields),
                               "이 표 키 열": st.column_config.SelectboxColumn(
                                   "이 표 키 열", options=[c.column for c in (s.columns if s else [])]),
                               "가져올 표": st.column_config.SelectboxColumn("가져올 표", options=others),
                               "그 표 키 열": st.column_config.SelectboxColumn("그 표 키 열", options=all_cols),
                               "가져올 값 열": st.column_config.SelectboxColumn("가져올 값 열", options=all_cols)})
            for j in t.joins or []:
                stt = join_stats(t, j, raw) if raw else {}
                rate = stt.get("rate", 0.0)
                msg = (f"{j.target}: 이어진 비율 {rate * 100:.0f}% ({stt.get('matched', 0)}/{stt.get('rows', 0)}행)"
                       + (f", 한 키에 값이 여럿인 행 {stt['multi_rows']}개" if stt.get("multi_rows") else ""))
                (st.warning("[확인 필요] " + msg) if rate < JOIN_OK else st.caption(msg))
            rb = t.round_by or ""
            if target == "responses" and (rb or "responded_at" in {a.target for a in t.columns}):
                rb = st.radio("회차 열이 없을 때 응답 시각으로 나누기", ["", *ROUND_BY], index=["", *ROUND_BY].index(rb),
                              horizontal=True, key=f"rb:{wk}",
                              format_func=lambda x: x or "나누지 않음(회차 열이나 상수)")
            for e in errs:
                st.error(e)
            edits[t.source_id] = dict(
                target_table=target or None,
                assignments={r["원본 열"]: r["칸"] or "" for r in edited.to_dict("records")},
                question_columns=qcols,
                constants={r["칸"]: r["값"] for r in const.to_dict("records") if r.get("칸")},
                joins=[{"target": r["칸"], "key_column": r["이 표 키 열"], "from_table": r["가져올 표"],
                        "from_key": r["그 표 키 열"], "from_value": r["가져올 값 열"]} for r in jed.to_dict("records")],
                round_by=rb)
    new = m
    for sid, e in edits.items():
        new = data.apply_table_edit(new, sid, **e)
    dirty = _norm(new) != _norm(m)
    if st.button("고친 매핑 저장", disabled=not dirty, key=f"save_map:{run_id}"):
        found = data.save_mapping(store, run_id, new, _user())
        _flash("매핑을 저장했습니다." + (f" 검사에 걸린 표 {len(found)}개가 있습니다." if found else " 검사를 통과했습니다."))
        st.rerun()
    if dirty:
        return "저장하지 않은 수정이 있습니다. 먼저 '고친 매핑 저장'을 누르세요."
    if issues:
        return "검사에 걸린 매핑이 있어 승인할 수 없습니다. 고친 뒤 저장하세요."
    return None


def _norm(m) -> list:
    out = []
    for t in m.tables:
        out.append((t.source_id, t.target_table, sorted((a.column, a.target) for a in t.columns),
                    sorted(t.question_columns), sorted((c.target, str(c.value)) for c in t.constants),
                    sorted((j.target, j.key_column, j.from_table, j.from_key, j.from_value) for j in t.joins or []),
                    t.round_by or ""))
    return out


# --------------------------------------------------------------------------- 원인 코딩


def cause_section(store, run_id: str, card: ApprovalCard, rv) -> str | None:
    ex = card.extra
    names: dict[str, str] = ex.get("code_names", {})
    freq: dict[str, dict[str, int]] = ex.get("frequency", {})
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**코드별 글 수 (AI 제안 기준)**")
        types = list(freq)
        codes = sorted({c for v in freq.values() for c in v})
        rows = [{"코드": c, "이름": names.get(c, ""), **{t: freq[t].get(c, 0) for t in types}} for c in codes]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    with c2:
        st.markdown("**새 코드 후보 (C99)**")
        cands = ex.get("candidates", [])
        if cands:
            st.dataframe(pd.DataFrame([{"주제": c["topic"], "건수": c["count"],
                                        "예시": rv.text(c["quotes"][0]) if c["quotes"] else ""} for c in cands]),
                         hide_index=True, width="stretch")
        else:
            st.caption("없음")
        urgent = ex.get("urgent", [])
        if urgent:
            st.markdown(f"**급한 응답 (C16) {len(urgent)}건** — 담당자에게 바로 넘길 것")
            for u in urgent:
                st.markdown(f"- {rv.customer(u['customer_code'], u['customer_type'])}: {rv.text(u['text'])}")
    st.markdown("**확인할 글** — AI 제안이 틀렸으면 '사람 결정'에서 코드를 고르고 저장하세요. 비워 두면 AI 제안대로 갑니다.")
    saved = store.get(run_id, "cause_overrides") or {}
    options = [""] + list(names) + [NO_CAUSE]
    rows = []
    for j in card.judgments:
        v = saved.get(j.number) or saved.get(j.key) or []
        v = v if isinstance(v, list) else [v]
        rows.append({"번호": j.number, "AI 제안": j.proposal, "사람 결정": v[0] if v else "",
                     "둘째 코드": v[1] if len(v) > 1 else "", "확신": j.confidence, "글": rv.text(j.subject),
                     "이유": rv.text(j.reason), "묶음": j.group})
    edited = st.data_editor(
        pd.DataFrame(rows), hide_index=True, width="stretch", key=f"cause:{run_id}",
        column_config={"사람 결정": st.column_config.SelectboxColumn("사람 결정", options=options),
                       "둘째 코드": st.column_config.SelectboxColumn("둘째 코드", options=[""] + list(names))},
        disabled=["번호", "묶음", "글", "AI 제안", "이유", "확신"])
    decisions = {}
    for r in edited.to_dict("records"):
        picked = [x for x in (r["사람 결정"], r["둘째 코드"]) if x]
        if picked:
            decisions[str(r["번호"])] = picked
    current = {k: (v if isinstance(v, list) else [v]) for k, v in saved.items()}
    dirty = decisions != current
    if st.button("사람 결정 저장", disabled=not dirty, key=f"save_cause:{run_id}"):
        try:
            data.save_overrides(store, run_id, decisions, _user())
            _flash(f"사람 결정 {len(decisions)}건을 저장했습니다.")
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    if dirty:
        return "저장하지 않은 사람 결정이 있습니다. 먼저 '사람 결정 저장'을 누르세요."
    return None


# --------------------------------------------------------------------------- 지식 추출


def knowledge_section(store, run_id: str, card: ApprovalCard, rv) -> str | None:
    for f, e in (card.extra.get("unread_docs") or {}).items():
        st.error(f"읽지 못한 문서: {f} — {e[:200]}. 운영진에게 PDF나 DOCX로 다시 요청하세요.")
    for f in card.extra.get("table_lost_docs") or []:
        st.warning(f"표 내용 빠짐: {f} — LibreOffice 변환이 안 돼 hwp5txt로 읽었습니다. 표 안의 글은 추출에 쓰이지 않습니다.")
    st.markdown("**추출 항목** — 기간 확인 필요 항목이 맨 위입니다. 넣거나 뺄 항목은 '결정'에서 고르고 저장하세요. "
                "비워 두면 지금 상태(포함, 기본 제외 등) 그대로 갑니다.")
    saved = store.get(run_id, "knowledge_overrides") or {}
    rows = [{"번호": j.number, "묶음": j.group, "결정": saved.get(j.key, ""), "내용": rv.text(j.subject),
             "AI 제안": j.proposal, "근거": rv.text(j.reason), "원문 위치": _evidence(j, rv), "확신": j.confidence}
            for j in card.judgments]
    edited = st.data_editor(
        pd.DataFrame(rows), hide_index=True, width="stretch", key=f"know:{run_id}",
        column_config={"결정": st.column_config.SelectboxColumn("결정", options=["", "포함", "제외"])},
        disabled=["번호", "묶음", "내용", "AI 제안", "근거", "원문 위치", "확신"])
    decisions = {str(r["번호"]): r["결정"] for r in edited.to_dict("records") if r["결정"]}
    dirty = decisions != saved
    if st.button("결정 저장", disabled=not dirty, key=f"save_know:{run_id}"):
        try:
            data.save_knowledge_overrides(store, run_id, decisions, _user())
            _flash(f"지식 추출 결정 {len(decisions)}건을 저장했습니다.")
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    if dirty:
        return "저장하지 않은 결정이 있습니다. 먼저 '결정 저장'을 누르세요."
    return None


# --------------------------------------------------------------------------- 결정


def questionnaire_section(store, run_id: str, card: ApprovalCard, rv, aid: int) -> None:
    """설문마다 문항 전체(바꾸지 않는 문항 포함)와 받는 사람. 영업 팀장이 새 문항의 문구와 선택지를 고칠 수 있고,
    고친 문항은 코드 검사를 다시 돌려 결과를 바로 보인다(자동 검수는 다시 하지 않음)."""
    from axagent.decide.questionnaire import CAUSE_SOURCE, FORMS, Question, option_label, survey_seconds

    ex = card.extra or {}
    rec = ex.get("recipients") or {}
    caps = ex.get("seconds_cap") or {}
    current = store.get(run_id, "questionnaire")
    surveys: dict[str, list[dict]] = {}
    for q in current or [q for qs in (ex.get("surveys") or {}).values() for q in qs]:
        surveys.setdefault(q["survey"], []).append(q)
    for survey, qs in surveys.items():
        r = rec.get(survey) or {}
        inc = [q for q in qs if q["status"] == "포함"]
        cap = caps.get(survey, 300) if isinstance(caps, dict) else caps
        per = survey_seconds([Question.model_validate(q) for q in qs], survey)
        secs = ", ".join(f"{t} {s}초" if t else f"{s}초" for t, s in per.items())
        st.markdown(f"**{survey}** · 문항 {len(inc)}개 · 예상 응답 {secs} / 상한 "
                    f"{cap}초 · 받는 사람 {r.get('count', 0)}"
                    + (f" (수신 동의 없음 {r['excluded_no_consent']}명 뺌)" if r.get("excluded_no_consent") else "")
                    + f" · {r.get('channel', '')}")
        st.dataframe(pd.DataFrame([{
            "문항": q["qid"], "출처": q["source"], "받는 유형": ", ".join(q.get("target_types") or []) or "모두",
            "질문": rv.text(q["text"]), "응답 유형": q["qtype"],
            "형식": q.get("form") or "", "선택지 [연결 원인 코드]": _options_with_codes(q, option_label),
            "선택": "선택 응답" if q.get("optional") else "", "시간(초)": q["seconds"], "상태": q["status"],
            "바꾸지 않음": "예" if q["fixed"] else "", "검수": (q.get("review") or {}).get("status", ""),
            "고친 사람": q.get("edited_by") or ""} for q in qs]), hide_index=True, width="stretch")
    cause_qs = [q for qs in surveys.values() for q in qs if q["source"] == CAUSE_SOURCE]
    if cause_qs:
        st.markdown("**원인 문항 선택지** (코드가 골라 LLM을 부르지 않음. 고른 이유: 가설 코드 → 지난 회차 그 유형의 빈도 → "
                    "부족하면 코드북 순서. 같은 코드는 회차가 바뀌어도 같은 문구)")
        st.caption("보이는 순서는 응답자마다 다름 (첫 선택지를 더 고르는 경향 때문에 섞음. 기타와 해당 없음은 늘 맨 끝). "
                   "아래 순서는 고른 순서일 뿐 보이는 순서가 아닙니다.")
        st.dataframe(pd.DataFrame([
            {"문항": q["qid"], "받는 유형": ", ".join(q.get("target_types") or []) or "개인 고객", "순서": i + 1,
             "선택지": o, "원인 코드": "+".join(cs), "고른 이유": why}
            for q in cause_qs
            for i, (o, cs, why) in enumerate(zip(q["options"], q.get("option_codes") or [[]] * len(q["options"]),
                                                 q.get("option_reasons") or [""] * len(q["options"])))]),
            hide_index=True, width="stretch")
    plan = ex.get("hypothesis_plan") or []
    if plan:
        st.markdown("**가설 처리** (받는 사람 무리마다 가장 위 가설 하나는 사실이나 정도를 묻고, 나머지는 원인 문항 선택지로 "
                    "확인. '왜'는 다시 묻지 않음. C16은 자유 의견과 인터뷰에서만)")
        st.dataframe(pd.DataFrame([
            {"가설": r["hypothesis"], "설문": r["survey"], "대상": r["target_type"], "원인 코드": ", ".join(r["cause_codes"]),
             "이미 묻는 코드(문항)": ", ".join(f"{c}({w})" for c, w in (r.get("covered_by") or {}).items()),
             "처리": r["status"], "가설 확인 문항": r.get("question", "")}
            for r in plan]), hide_index=True, width="stretch")
    editable = [q for qs in surveys.values() for q in qs if not q["fixed"]]
    if editable:
        st.markdown("**새 문항 고치기** (고치면 코드 검사만 다시 돌립니다. 자동 검수는 다시 하지 않습니다)")
        for q in editable:
            with st.expander(f"{q['qid']} · {q['survey']} · {rv.text(q['text'])}", expanded=False):
                text = st.text_input("문항", value=q["text"], key=f"qe_text:{aid}:{q['qid']}")
                form = st.selectbox("형식", list(FORMS), index=list(FORMS).index(q["form"]) if q.get("form") in FORMS else 0,
                                    key=f"qe_form:{aid}:{q['qid']}")
                opts = st.text_input("선택지 ( / 로 나눔, 원인 코드는 선택지 뒤 [C03]처럼)",
                                     value=_options_with_codes(q, option_label), key=f"qe_opt:{aid}:{q['qid']}")
                if q.get("edited_by"):
                    if q.get("human_check"):
                        st.warning(f"{q['edited_by']}가 고친 문항. 코드 검사: " + "; ".join(q["human_check"]))
                    else:
                        st.success(f"{q['edited_by']}가 고친 문항. 코드 검사 통과")
                if q.get("source") == "고객 노하우":           # 36부: 정해진 문구라 빼기도 둠
                    gone = q["status"] == data.REMOVED_BY_PERSON
                    if st.button("다시 넣기" if gone else "이 문항 빼기", key=f"qe_rm:{aid}:{q['qid']}"):
                        data.toggle_question(store, run_id, q["qid"], _user(), remove=not gone)
                        _flash(f"{q['qid']}를 " + ("다시 넣었습니다." if gone else "뺐습니다."))
                        st.rerun()
                if st.button("고친 문항 저장", key=f"qe_save:{aid}:{q['qid']}"):
                    try:
                        e = data.save_questionnaire_edit(store, run_id, q["qid"], text, opts, _user(), form=form)
                    except ValueError as err:
                        st.error(str(err))
                    else:
                        _flash(f"{q['qid']}를 고쳤습니다. " + ("코드 검사에 걸림: " + "; ".join(e["check"])
                                                           if e["fails"] else "코드 검사 통과"))
                        st.rerun()
    st.markdown("**새 문항 판단**")
    judgments_table(card.judgments, rv)


def _options_with_codes(q: dict, label) -> str:
    codes = list(q.get("option_codes") or [])
    codes += [[]] * (len(q.get("options") or []) - len(codes))
    return " / ".join(label(o, cs) for o, cs in zip(q.get("options") or [], codes))


def interview_section(store, run_id: str, rv) -> None:
    """인터뷰 마감. 저장된 대화를 바로 읽어 상태를 보인다. 승인하면 마감하고 결과를 결정에 반영한다."""
    from axagent.decide import interview as iv

    sessions = iv.load_sessions(store, run_id)
    st.info("승인하면 인터뷰를 마감합니다. 대화 기록과 QR은 왼쪽 메뉴 '인터뷰'에서 봅니다.")
    st.dataframe(pd.DataFrame([{
        "거래처": rv.customer(s.account, s.customer_type), "경로": s.route, "시연": "예" if s.demo else "",
        "상태": s.status, "질문 수": s.questions, "원인": ", ".join(c["code"] for c in s.causes),
        "넘김": "C16" if s.urgent else ""} for s in sessions]), hide_index=True, width="stretch")
    for s in [x for x in sessions if x.urgent]:
        st.error(f"담당자에게 넘김: {rv.customer(s.account, s.customer_type)} · '{s.urgent['quote']}'")


def sector_view(store, run_id: str, units: list, ref) -> None:
    """승인 ②의 섹터별 묶음(24부). 실행 한도는 회사 전체 하나를 그대로 쓰고, 섹터별 사용량만 보인다.
    개인 고객 발송은 원인 × 사용 상황 × 구매 단계 묶음(작은 묶음은 합침)과 묶음별로 권하는 액션."""
    from axagent.sectors import SK, enabled, load_book
    from axagent.sectors import people as pp
    from axagent.sectors import plan as spl

    run = store.get_run(run_id)
    assign = store.get(run_id, "sector_assign")
    if not enabled(run["config"]) or not assign:
        return
    book = load_book(run["config"].get("assets_dir"))
    by_type = {i.customer_type: i.sector for i in book.industries if i.customer_type}
    rows = spl.unit_sector_rows(units, assign, by_type)
    with st.container(border=True):
        st.markdown("**섹터별로 보기** — 실행 한도는 회사 전체 하나(위 한도 그대로), 아래는 섹터별 사용량")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"비용(원)": st.column_config.NumberColumn("비용(원)", format="localized")})
        timing_of = {}                      # 업종 성수기로 정한 실행 권장 시기(처방 단계가 붙임, 검토 전 처방에도 있음)
        for p in (store.get(run_id, "prescriptions_before_review") or []) + (store.get(run_id, "prescriptions") or []):
            if p.get("timing"):
                timing_of[(p.get("target"), p.get("action_id"))] = p["timing"]
        trows = [{"단위": u.unit_id, "대상": it.target, "세부 업종": (assign.get(it.target) or {}).get("industry", ""),
                  "권장 기한": t["due"], "이유": t["reason"]}
                 for u in units for it in getattr(u, "items", []) or []
                 if (t := timing_of.get((it.target, u.action_id)))]
        if trows:
            st.caption("실행 권장 시기: 그 업종 지수가 가장 높은 달(성수기) 한 달 전까지. 기한을 바꾸지는 않고 참고로 보임")
            st.dataframe(pd.DataFrame(trows), hide_index=True, width="stretch")
        causes: dict[str, list[str]] = {}
        for x in store.get(run_id, "cause_codes") or []:
            if x.get("customer_code"):
                causes.setdefault(str(x["customer_code"]), []).extend(h["code"] for h in x.get("codes") or [] if h.get("code"))
        occ = pp.main_occasion(store.get(run_id, "occasion_codes") or [])
        groups = spl.personal_groups(units, causes, occ, store.get(run_id, "purchase_stages") or {},
                                     {o.code: o.name for o in book.occasions}, ref.all_actions,
                                     int(SK.get(ref.th, SK.GROUP_MIN)))
        if groups:
            st.caption(f"개인 고객 발송 묶음(원인 × 사용 상황 × 구매 단계). {int(SK.get(ref.th, SK.GROUP_MIN))}명보다 작은 묶음은 "
                       "원인 × 상황, 그다음 원인으로 합침. 연령대·성별은 묶음 통계로만 쓰고 대상을 고르는 데 쓰지 않음")
            st.dataframe(pd.DataFrame([{k: v for k, v in g.items() if k != "people"} for g in groups]),
                         hide_index=True, width="stretch")


def actionplan_section(store, run_id: str, card: ApprovalCard, rv, aid: int) -> str | None:
    """승인 ②. 묶음은 한 번, 비용 처방은 한 건씩 승인하거나 사유를 적어 반려한다. 반려가 있으면 그 처방만 다시 고르게 보낸다."""
    from axagent.decide.actionplan import (
        APPROVED, PENDING, REJECTED, SEND_SLOTS, SINGLE, Unit, control_text, notice_blocked, template_for,
    )
    from axagent.refdata import load_refdata

    ex = card.extra or {}
    # 사람이 안내문을 고치면 action_units가 바뀌므로 카드에 담긴 것보다 저장된 최신 단위를 읽는다
    units = [Unit.model_validate(u) for u in store.get(run_id, "action_units") or ex.get("units") or []]
    ref = load_refdata(store.get_run(run_id)["config"].get("assets_dir"))
    saved = store.get(run_id, "action_decisions") or {}
    jud = {j.key: j for j in card.judgments}
    for b in ex.get("limit_basis") or []:
        st.caption(b.replace("~", "\\~"))           # 범위의 ~가 마크다운 취소선으로 읽히지 않게
    st.dataframe(pd.DataFrame([{
        "번호": jud[u.unit_id].number if u.unit_id in jud else "", "단위": u.title(),
        "대상": ", ".join(rv.customer(t, i.customer_type) if i.kind == "거래처" else t
                          for t, i in zip(u.targets, u.items)),
        "비용(원)": f"{u.cost_total:,.0f}", "안내문": u.notice.status or "",
        "확인할 것": "; ".join(u.flags + ([control_text(u, _control_min(store, run_id))] if u.control else [])
                           + (["승인 불가: 안내문 빈칸"] if notice_blocked(u) else [])),
        "확신": jud[u.unit_id].confidence if u.unit_id in jud else "",
        "저장된 결정": (saved.get(u.unit_id) or {}).get("decision", PENDING)} for u in units]),
        hide_index=True, width="stretch")
    sector_view(store, run_id, units, ref)          # 24부: 섹터를 켠 실행만(없으면 아무것도 그리지 않음)
    choice: dict[str, dict] = {}
    opts = [PENDING, APPROVED, REJECTED]
    for u in units:
        j = jud.get(u.unit_id)
        d = saved.get(u.unit_id) or {}
        head = f"{j.number if j else ''}. {u.title()} · {u.cost_total:,.0f}원" + (" · 확인 필요" if j and j.needs_check else "")
        with st.expander(head, expanded=u.mode == SINGLE or bool(j and j.needs_check) or bool(u.flags)):
            if u.flags:
                for f in u.flags:
                    st.warning(rv.text(f))
            st.markdown(f"**판단 이유** {rv.text(j.reason if j else '')}")
            st.markdown("**대상** " + ", ".join(
                rv.customer(i.target, i.customer_type) if i.kind == "거래처" else i.target for i in u.items)
                + f" · 담당 {u.owner} · {u.channel}")
            if u.control:
                st.info(control_text(u, _control_min(store, run_id)) + ". 다음 회차에 보낸 쪽과 비교해 처방 효과를 잽니다.")
            if u.notice.body:
                st.markdown(f"**안내문 샘플** ({u.notice.channel}, 첫 대상 기준, {u.notice.status})"
                            + (f" · {u.notice.edited_by}가 고침" if u.notice.edited_by else ""))
                st.info(f"{u.notice.title}\n\n{rv.text(drop_evidence_ids(u.notice.body))}")
                t = template_for(u.action_id, ref)
                editable = [k for k in (t.variables if t else []) if k not in SEND_SLOTS]
                stop = notice_blocked(u)
                if stop:
                    st.error(f"승인할 수 없습니다. {stop}. 아래에서 칸을 채우거나 고치면 금지 표현과 문체 검사를 다시 돌립니다.")
                if editable:
                    with st.expander("안내문 칸 채우기와 고치기", expanded=bool(stop)):
                        vals = {}
                        for k in editable:
                            cur = u.notice.slots.get(k, "")
                            vals[k] = st.text_input(k, value="" if cur.startswith("[확인 필요") else cur,
                                                    key=f"apn:{aid}:{u.unit_id}:{k}")
                        if st.button("안내문 저장하고 다시 검사", key=f"apn_save:{aid}:{u.unit_id}"):
                            try:
                                e = data.save_notice_edit(store, run_id, u.unit_id, vals, _user())
                            except ValueError as err:
                                st.error(str(err))
                            else:
                                _flash(f"안내문을 고쳤습니다: {e['status']}")
                                st.rerun()
            else:
                st.caption(u.notice.status)
            for i in u.items:
                for r in i.rejections:
                    st.caption(f"반려 반영: {r['action']} {r.get('action_name', '')} 반려 ({r['by']}: {r['reason']}) "
                               f"→ {i.action_id} {i.action_name}로 다시 고름")
            c1, c2 = st.columns([1, 2])
            pick = c1.radio("결정", opts, index=opts.index(d.get("decision", PENDING)), horizontal=True,
                            key=f"ap:{aid}:{u.unit_id}")
            why = c2.text_input("반려 사유", value=d.get("reason", ""), key=f"apr:{aid}:{u.unit_id}",
                                disabled=pick != REJECTED, placeholder="예: 이 매장은 이미 다음 주 방문이 잡혀 있음")
            choice[u.unit_id] = {"decision": pick, "reason": why}
    if ex.get("held"):
        with st.expander(f"승인 대상이 아닌 처방 {len(ex['held'])}건 (한도 초과, 할인 검사, 반려 보류)"):
            st.dataframe(pd.DataFrame([{"대상": rv.customer(h["target"]), "액션": f"{h['action_id']} {h['action_name']}",
                                        "상태": h["status"], "메모": " / ".join(h["notes"])} for h in ex["held"]]),
                         hide_index=True, width="stretch")
    if st.button("결정 저장", key=f"ap_save:{aid}"):
        try:
            data.save_action_decisions(store, run_id, choice, _user())
        except ValueError as e:
            st.error(str(e))
        else:
            _flash("승인 ② 결정을 저장했습니다.")
            st.rerun()
    changed = any((saved.get(k) or {}).get("decision", PENDING) != v["decision"] or
                  (v["decision"] == REJECTED and (saved.get(k) or {}).get("reason", "") != v["reason"].strip())
                  for k, v in choice.items())
    rejected = {k: d for k, d in saved.items() if d["decision"] == REJECTED}
    undecided = [u for u in units if u.unit_id not in saved]
    if changed:
        return "저장하지 않은 결정이 있습니다. 먼저 '결정 저장'을 누르세요."
    if rejected:
        st.warning(f"반려한 단위 {len(rejected)}개. 그 처방만 사유를 붙여 다시 고릅니다(한 번). 다시 고른 처방이 또 "
                   "반려되거나 남은 후보가 없으면 보류합니다.")
        if st.button("반려한 처방 다시 고르기", type="primary", key=f"ap_rework:{aid}"):
            summary = "; ".join(f"{k}: {d['reason']}" for k, d in rejected.items())
            _flash(data.decide(store, run_id, False, by=_user(), comment=summary))
            st.rerun()
        return "반려한 처방이 있어 승인할 수 없습니다. '반려한 처방 다시 고르기'를 누르세요."
    if undecided:
        return f"결정하지 않은 단위가 {len(undecided)}개 있습니다. 묶음과 비용 처방마다 승인이나 반려를 골라 저장하세요."
    return None


REJECT_EXAMPLE = {   # 32부 B4: 카드 종류에 맞는 반려 사유 예시
    "plan_action": "예: 웨딩홀은 예식 당일 설치가 어려워 대상에서 빼야 함. 키트 비용도 본사 확인 전",
    "update_rx": "예: 이 거래처는 다음 주 방문에서 직접 확인한 뒤 처방을 정함",
    "mapping": "예: 회차는 열이 아니라 상수 3으로",
}


def decision(store, it: dict, card: ApprovalCard | None, blocked: str | None) -> None:
    aid, run_id = it["approval_id"], it["run_id"]
    st.divider()
    st.markdown("#### 결정")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**승인**")
        ok = st.checkbox("근거를 확인했고 이 제안대로 진행합니다", key=f"confirm:{aid}")
        if blocked:
            st.warning(blocked)
        if st.button("승인", type="primary", disabled=bool(blocked) or not ok, key=f"approve:{aid}"):
            _flash(data.decide(store, run_id, True, by=_user()))
            st.rerun()
    with c2:
        st.markdown("**반려**")
        closes = card is not None and card.kind in ("plan_action", "update_rx")      # 32부: 다시 돌지 않고 닫는 카드
        st.caption(f"반려하면 {card.reject_to if card else '같은 단계를 다시 진행'}. "
                   + ("사유는 기록에 남습니다." if closes else "사유는 다음 AI 호출 지시에 그대로 붙습니다."))
        reason = st.text_area("반려 사유", key=f"reason:{aid}",
                              placeholder=REJECT_EXAMPLE.get(card.kind if card else "", "예: 회차는 열이 아니라 상수 3으로"))
        if st.button("반려", disabled=not reason.strip(), key=f"reject:{aid}"):
            _flash(data.decide(store, run_id, False, by=_user(), comment=reason))
            st.rerun()


def _control_min(store, run_id: str) -> int:
    """설정값 표 '대조군 효과 판단 최소 인원'."""
    from axagent.refdata import K, load_refdata

    return load_refdata(store.get_run(run_id)["config"].get("assets_dir")).th.int(K.CONTROL_JUDGE_MIN)


def breakthrough_section(store, run_id: str) -> None:
    """승인 ②(8부): 돌파구에서 고친 추천(실행 계획에 들어감)과 '우리가 실제로 한 일' 기록 칸."""
    from axagent.ui import nav
    from axagent.ui.breakthrough_page import add_field_record, edits

    cases = store.get(run_id, "breakthrough") or {}
    gs = [g for g in cases.get("groups") or [] if g.get("investigate")]
    if not gs:
        return
    with st.expander(f"돌파구 추천과 현장 기록 · 묶음 {len(gs)}개"):
        ed = edits(store, run_id)
        for g in gs:
            e = ed.get(g["gid"])
            st.markdown(f"**{g['key']}** · 위험 {g['n']}곳" + (f" · 우리 방식: {e['edited']}" if e else ""))
            if e:
                st.caption(f"원래 추천: {e['original']} · {e['by']} {e['at']} · 승인하면 실행 계획(case_notes)에 들어갑니다")
        with st.form(key=f"ap-field:{run_id}", clear_on_submit=True):
            c = st.columns([3, 4])
            gid = c[0].selectbox("묶음", [g["gid"] for g in gs], format_func=lambda k: next(x["key"] for x in gs if x["gid"] == k))
            text = c[1].text_input("우리가 실제로 한 일(짧게)")
            if st.form_submit_button("현장 기록 저장") and text.strip():
                g = next(x for x in gs if x["gid"] == gid)
                add_field_record(store, run_id, unit_kind="묶음", unit=gid, group_key=g["key"], text=text, role=shell.role())
                st.success("현장 기록을 저장했습니다.")
        if "breakthrough" in nav.PAGES:
            st.page_link(nav.PAGES["breakthrough"], label="돌파구에서 보기", query_params={"run": run_id})


def brief_downloads(store, run_id: str) -> None:
    """승인 ②(10부): 담당자별 방문 브리핑을 한 번에(PDF 묶음). 거래처 처방만."""
    from axagent.brief import visit as bv
    from axagent.refdata import load_refdata

    own = bv.owners(store, run_id)
    if not own:
        return
    with st.expander(f"담당자별 방문 브리핑 · {len(own)}명"):
        run = store.get_run(run_id)
        rv = data.revealer(store, run_id)
        types = {r["code"]: r.get("customer_type") or "" for r in store.get(run_id, "blindspots") or []}
        for owner, codes in own.items():
            c = st.columns([3, 2])
            c[0].caption(f"{owner} · 거래처 {len(codes)}곳: {', '.join(codes)}")
            if c[1].button("브리핑 묶음 만들기", key=f"bz:{run_id}:{owner}"):
                z = bv.owner_zip(store, run_id, owner, llm=data.llm_for(run), ref=load_refdata(run["config"].get("assets_dir")),
                                 name_of=lambda code: rv.customer(code, types.get(code, "")))
                c[1].download_button("내려받기", z, file_name=f"방문브리핑_{owner}.zip", mime="application/zip",
                                     key=f"bzd:{run_id}:{owner}")


def auto_applied(store) -> None:
    """9부: 매핑 틀로 자동 적용한 열 매핑 기록. 데이터 담당자가 되돌리면 그 실행은 틀 없이 열 매핑부터 다시 돌고 승인을 받는다."""
    from axagent.track.templates import AUTO_BY

    recs = []
    for r in store.list_runs(50):
        for a in store.approvals(r["run_id"]):
            if a.get("decided_by") == AUTO_BY and a["status"] == "approved":
                recs.append((r["run_id"], a))
    if not recs:
        return
    with st.expander(f"자동 적용 기록 {len(recs)}건 (매핑 틀과 열 구성이 같아 승인 없이 적용)"):
        for rid, a in recs[:20]:
            c = st.columns([5, 1])
            c[0].caption(f"{data.run_label(rid)} · {a['step']} · {(a.get('summary') or '').splitlines()[0][:80]}")
            if shell.role() in (shell.ALL_ROLES, "데이터 담당자") and c[1].button("되돌리기", key=f"revert:{rid}:{a['id']}"):
                data.revert_auto_mapping(store, rid)
                st.session_state["flash"] = f"{rid}: 매핑 틀 없이 열 매핑부터 다시 돌립니다(데이터 담당자 승인 필요)."
                st.rerun()

