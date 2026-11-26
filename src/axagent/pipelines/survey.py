"""본선 파이프라인. 최소 경로(M0~M10)를 블록마다 단계로 붙여 간다.

지금 있는 단계
- ingest [코드]: 받은 파일을 원본 그대로 저장하고 표와 본문을 읽는다 (M1)
- map [LLM 한 번 호출] + [사람]: 열 요약, 매핑 제안, 승인 대기 (M2)
- build [코드]: 확인한 매핑으로 표준 테이블 생성 (M2)
- profile [코드] + [사람]: 고객 유형별 데이터 모드, 학습과 평가 기간 분리, 승인 대기 (M3)
- knowledge [LLM 한 번 호출] + [사람]: 회사 문서에서 사례, 설문 문항, 문체 예시 후보 추출, 일부 확인 대기 (M11)
- knowledge_finalize [코드]: 사람이 고친 포함과 제외 반영, 사례집 (M11)
- responses [코드]: 응답 테이블. 채널과 지역 정리, 품질 필터, 회차별 누적 (M5)
- cause_coding [LLM 한 번 호출] + [사람]: 자유응답과 영업 메모를 원인 코드북으로 분류, 일부 확인 대기 (M6)
- cause_finalize [코드]: 사람이 고친 코드 반영, 원인 집계와 새 코드 후보 (M6)
- analyze [코드]: 사각지대 네 신호와 세 단계 판정, 심층 조사 후보, 요약 목록 (M7)
- orchestrate [에이전트] + [코드]: 후보 거래처와 세그먼트마다 다음 행동, 근거 검사(D3, D4, 근거 ID, 수신 동의) (M8)

설정 (axagent new --pipeline survey --config '{...}')
- inputs: 읽을 파일 경로 목록 (필수)
- raw_dir: 원본 저장 위치 (기본 data/runs/<run_id>/raw)
- llm_mapping: false면 LLM 없이 규칙 제안만 쓴다 (기본 true)
- eval_start: 평가 회차 시작일(YYYY-MM-DD). 응답에 발송, 응답 시각이 없을 때 지정
- assets_dir: 설정값 표 위치 (기본 AX_ASSETS_DIR 또는 docs/assets)
- region_question: 박스 QR 응답의 지역을 정할 시군구 문항 ID. 없으면 문항 ID에 시군구, 지역, 거주가 든 문항
- history_run: 이전 실행 ID. 그 실행의 회차별 응답 책 위에 이번 회차를 쌓는다

산출물
- table:<표준 테이블>: 매핑 결과 전체
- train:<표>, eval:<표>: 기간을 자른 응답, 주문, 기기 기록, 영업 메모. 이후 단계는 train만 본다
- knowledge_items: 추출 항목(사례, 문항, 문체)과 원문 위치, 날짜, 상태. case_library, cases(학습용 사례집),
  cases_holdout(사례 분리에서 평가용으로 뗀 사례), company_questions, style_candidates. 사람이 고칠 때 knowledge_overrides
- responses:round:<회차>, response_book: 회차별 응답 책. 통과한 행, 걸린 제출의 사유와 행
- train:responses_clean, eval:responses_clean: 품질 필터를 통과한 분석용 응답
- response_flags: 품질 필터에 걸린 제출. 3단계 사각지대 점수의 신호
- cause_codes: 글마다 원인 코드와 원문 인용(가린 글 기준), 상태. cause_frequency, cause_candidates, cause_urgent,
  cause_review(무작위 확인 몫으로 잰 원인 코드 정확도)
- 사람이 고칠 때: cause_overrides에 {승인 화면 번호나 글 ID: 코드} 를 넣고 승인. 인터뷰어 코드는 interview_codes
- blindspots: 거래처마다 네 신호, 점수, 단계, 이유. deep_candidates: 심층 조사 후보(상위, 무작위).
  summary_list: 오케스트레이터에 넘길 요약(고객 코드와 등급 값만). interview_missing: 인터뷰 무응답 기록(B2에서 채움)
- orchestrator_decisions: 결정마다 결정, 이유, 근거 ID와 근거 원문(가린 글), 부른 도구, 코드가 바꾼 이유.
  orchestrator_log: 묶음별 모델 호출, 도구 호출, 시간, 비용, 본선 규모 예상. hypothesis_candidates: D1 가설 후보
- orchestrator: "agent" 또는 "rules". 없으면 OpenAI 공급자일 때 에이전트, 시연용 가상 LLM이면 규칙 기반
- orchestrator_model: 오케스트레이터 모델 이름 (없으면 LLM 계층의 단계 설정)
- seed: 무작위 후보, 묶음 나누기, 사례 분리, 무작위 추천, 사람 확인 표본의 씨앗. 없으면 받은 파일 내용의 지문(data_seed)이라
  같은 자료면 실행마다 같은 결과가 나온다(11/20: 실행 ID를 씨앗으로 쓰던 탓에 시연 실행마다 후보와 결정이 달라졌음)
"""

from __future__ import annotations

import time
from typing import Any, Callable

from pydantic import BaseModel
from collections import Counter, defaultdict
from pathlib import Path

from axagent.ingest.mapping import (
    SYSTEM_PROMPT,
    MappingProposal,
    TableSummary,
    build_tables,
    check_mapping,
    describe_mapping,
    enrich,
    llm_prompt,
    merge_with_rule,
    rule_propose,
    source_ids,
    summarize_table,
)
from axagent.config import Settings
from axagent.ingest.mapping import (
    build_vocabulary,
    business_index,
    business_link_counts,
    describe_business_link,
)
from axagent.ingest.masking import Pseudonymizer
from axagent.analysis.blindspot import (
    BlindSpotRules,
    compute_blindspots,
    describe_availability,
    known_problems,
    signal_availability,
    describe_blindspots,
    pick_candidates,
    summary_list,
)
from axagent.coding.cause import (
    ChoiceBank,
    apply_overrides,
    code_items,
    collect_items,
    describe_coding,
    expand_same_text,
    frequency,
    interview_results,
    new_code_candidates,
    review_index,
    review_sets,
    CauseResult,
)
from axagent.ingest.profile import build_profiles, describe_profiles
from axagent.ingest.responses import QualityRules, ResponseBook, describe_book, prepare_responses
from axagent.ingest.standard import TABLES
from axagent.ingest.readers import ReadError, Table, read_any, save_raw
from axagent.llm import LLMError
from axagent.llm.budget import TOKENS, describe_estimate, estimate_run, suggest_concurrency
from axagent.refdata import A, K, load_refdata
from axagent.review import roles
from axagent.review.cards import (
    ConfidenceRules, card_key, cause_card, mapping_card, profile_card, questionnaire_card,
)
from axagent.state import Context, Pipeline, Step, StepResult


def _tables(ctx: Context) -> dict[str, Table]:
    raw = ctx.get("raw_tables") or {}
    return {sid: Table(d["source"], d["columns"], d["rows"]) for sid, d in raw.items()}


def _dup_thresholds(ctx: Context) -> tuple[float, float]:
    """같은 내용 판정 기준(표 행 겹침, 문서 글 겹침). 설정값 표에 없으면 98%, 95%."""
    th = load_refdata(ctx.config.get("assets_dir")).th
    t = th.ratio(K.DUP_TABLE_OVERLAP) if K.DUP_TABLE_OVERLAP in th else 0.98
    d = th.ratio(K.DUP_DOC_SIMILARITY) if K.DUP_DOC_SIMILARITY in th else 0.95
    return t, d


def find_duplicates(ctx: Context, proposal: Any, tables: dict[str, Table]) -> list[dict]:
    """같은 내용 파일(규모 시험): 표는 매핑한 행이 거의 모두 겹치는 같은 종류의 표, 문서는 정규화한 본문이 같거나 거의 같은 것.
    데이터 담당자가 되돌린 파일(mapping_extras.use_duplicates)은 같은 내용이어도 쓴다."""
    from axagent.ingest import dedup

    keep = set((ctx.get("mapping_extras") or {}).get("use_duplicates") or [])
    t_thr, d_thr = _dup_thresholds(ctx)
    raw = ctx.get("raw_tables") or {}
    files = {sid: d.get("file", "") for sid, d in raw.items()}
    texts = {f: t for f, t in (ctx.get("raw_texts") or {}).items() if not f.lower().endswith((".csv", ".xlsx", ".xls"))}
    return dedup.table_duplicates(proposal, tables, files, t_thr, keep) + dedup.doc_duplicates(texts, d_thr, keep)


def run_seed(ctx: Context) -> str:
    """무작위 씨앗. 설정의 seed → 받은 파일 내용의 지문 → (둘 다 없을 때만) 실행 ID."""
    return str(ctx.config.get("seed") or ctx.get("data_seed") or ctx.run_id)


def ingest(ctx: Context) -> StepResult:
    inputs = ctx.config.get("inputs") or []
    if not inputs:
        raise ValueError("config.inputs에 읽을 파일 경로를 넣어 주세요")
    raw_dir = Path(ctx.config.get("raw_dir") or Path("data/runs") / ctx.run_id / "raw")
    loaded, texts, errors, warnings, info, digests = [], {}, {}, [], {}, []
    from axagent.ingest.exclude import expand_inputs, nfc

    from axagent.ingest.readers import judge

    th = load_refdata(ctx.config.get("assets_dir")).th
    min_chars = th.int(K.DOC_MIN_CHARS) if K.DOC_MIN_CHARS in th else 50
    files, skipped = expand_inputs(inputs)        # 에이전트 출력물과 내부 파일은 읽지 않고 경고(11/21 나 6, 다 6)
    lineless_on = ctx.config.get("lineless_tables", True) is not False
    lineless_max = int(ctx.config.get("lineless_max_pages") or 30)          # 실행 하나에서 모델로 정리할 쪽 수 상한
    lineless_log: dict[str, list] = {}
    for name, why in skipped:
        warnings.append(f"{name}: 읽지 않음 — {why}")
        ctx.log(f"{name}: 읽지 않음 ({why})")
    seen: dict[str, str] = {}
    seen_tables: dict[str, str] = {}
    import hashlib
    import json

    for p in files:
        name = nfc(p.name)                        # 맥에서 온 NFD 이름도 NFC로 맞춰 비교한다(다 5)
        try:
            saved, digest = save_raw(p, raw_dir)
            if digest in seen:                    # 같은 문서를 두 번 넣음: 완전히 같은 파일만 한 번 읽는다(다 7)
                why = f"내용이 {seen[digest]}와 완전히 같아 한 번만 읽음"
                skipped.append((name, why))
                warnings.append(f"{name}: 읽지 않음 — {why}")
                continue
            seen[digest] = name
            digests.append(digest)
            f = read_any(p)
            if f.lineless_pages:                  # 규모 시험: 선 없는 표로 보이는 쪽. 실제 모델일 때만 표로 정리(칸은 원문 검사)
                if lineless_on and getattr(ctx.llm, "can_web_search", False):
                    from axagent.ingest import lineless as ll

                    extra, w, lg = ll.tables_from_pages(f.lineless_pages, ll.asker(ctx.llm, ctx.run_id),
                                                        max_pages=lineless_max)
                    f.tables += extra
                    f.warnings += w
                    lineless_log[name] = lg
                    lineless_max = max(0, lineless_max - len(f.lineless_pages))
        except (ReadError, OSError) as e:
            errors[name] = str(e)
            j = judge(None, str(e))
            info[name] = {"kind": p.suffix.lower().lstrip("."), "via": [], "tables": 0, "table_lost": False,
                          **{k: v for k, v in j.items() if k != "warnings"}, "warnings": [str(e)], "n_warnings": 1}
            continue
        # 파일마다 어떤 경로로 읽었는지. hwp5txt로 넘어간 문서는 표 내용이 빠졌다는 뜻이라 지식 추출 카드에 보인다
        for t in f.tables:                        # 다른 파일의 표와 내용이 완전히 같으면 알린다(합치지는 않음, 11/21 다)
            fp = hashlib.sha256(json.dumps([t.columns, t.rows], ensure_ascii=False).encode()).hexdigest()
            if fp in seen_tables and seen_tables[fp] != name:
                f.warnings.append(f"표 {t.source}의 내용이 {seen_tables[fp]}의 표와 완전히 같음. 같은 자료를 두 번 넣었다면 "
                                  "하나는 매핑에서 '쓰지 않음'으로(두 번 세지 않게)")
            seen_tables.setdefault(fp, name)
        j = judge(f, min_chars_per_page=min_chars)       # 문서 상태: 정상, 글자 없음, 적게 뽑힘, 오류(11/21 다)
        if j["status"] != "정상":
            f.warnings.append(j["why"])
            j["warnings"] = len(f.warnings)
        info[name] = {"kind": f.kind, "via": f.via, "tables": len(f.tables),
                      "table_lost": any(w.startswith("표 내용 빠짐") for w in f.warnings),
                      "warnings": f.warnings, **{k: v for k, v in j.items() if k != "warnings"}, "n_warnings": j["warnings"]}
        loaded += [(name, t) for t in f.tables]
        if f.text.strip():
            texts[name] = f.text
        warnings += [f"{name}: {w}" for w in f.warnings]
        ctx.log(f"{name}: {f.kind}, 표 {len(f.tables)}개, 경로 {'+'.join(f.via)}, sha256 {digest[:12]}")
    if not loaded and not texts:
        raise ReadError(f"읽은 파일이 없습니다: {errors}")
    ids = source_ids(loaded)
    raw_tables = {sid: {"file": name, "source": t.source, "columns": t.columns, "rows": t.rows}
                  for sid, (name, t) in zip(ids, loaded)}
    data_seed = "data-" + hashlib.sha256("|".join(sorted(digests)).encode()).hexdigest()[:12]   # 파일 이름은 넣지 않음
    return StepResult.next(
        f"표 {len(raw_tables)}개, 본문 {len(texts)}개, 실패 {len(errors)}개" + (f", 읽지 않은 파일 {len(skipped)}개" if skipped else ""),
        raw_tables=raw_tables, raw_texts=texts, ingest_errors=errors, ingest_warnings=warnings, read_info=info,
        data_seed=data_seed, ingest_skipped=[{"file": n, "why": w} for n, w in skipped], lineless_tables=lineless_log,
    )


def read_summary(info: dict, skipped: list[dict], dups: list[dict] | None = None) -> list[dict]:
    """파일마다 읽기 요약(11/21 다): 상태, 읽은 행 수, 열 수, 시트 수, 경고 수. 열 매핑 카드 맨 위에 보인다.
    같은 내용 파일(규모 시험)은 상태를 '같은 내용'으로 두고 어느 파일과 같은지 적는다."""
    same: dict[str, str] = {}
    for d in dups or []:
        if d.get("kept"):
            continue
        how = f"행 {d['overlap'] * 100:.0f}% 겹침" if d["kind"] == "표" else f"글 {d['similarity'] * 100:.0f}% 겹침"
        same.setdefault(d["file"], f"같은 내용: {d['same_as']}와 같음({how}) — 한 번만 씀(매핑 카드에서 되돌릴 수 있음)")
    out = [{"file": name, "kind": x.get("kind", ""), "status": "같은 내용" if name in same else x.get("status", "정상"),
            "rows": x.get("rows", 0), "cols": x.get("cols", 0), "sheets": x.get("sheets"), "pages": x.get("pages"),
            "warnings": x.get("n_warnings", len(x.get("warnings") or [])),
            "notes": ([same[name]] if name in same else []) + list(x.get("warnings") or [])[:6]}
           for name, x in info.items()]
    out += [{"file": k["file"], "kind": "", "status": "읽지 않음", "rows": 0, "cols": 0, "sheets": None, "pages": None,
             "warnings": 1, "notes": [k["why"]]} for k in skipped]
    return out


def map_columns(ctx: Context) -> StepResult:
    tables = _tables(ctx)
    raw = ctx.get("raw_tables")
    pseudo = Pseudonymizer(ctx.get("pseudonyms") or {})
    summaries = [summarize_table(sid, raw[sid]["file"], t, pseudo) for sid, t in tables.items()]
    rule = rule_propose(summaries)
    notes: list[str] = []
    dropped: list[dict[str, str]] = []           # 모델 제안 중 검사에 걸려 버린 칸(11/21 나)
    proposal = rule
    llm_used = False
    tm = _template_match(ctx, summaries)          # 9부: 같은 열 구성의 매핑 틀이 있으면 그 매핑을 쓴다
    all_same = bool(tm) and len(tm["same"]) == len(summaries)
    raw_files = {sid: str(d.get("file", "")) for sid, d in (ctx.get("raw_tables") or {}).items()}
    doc_ids = {sid for sid, f in raw_files.items() if f.lower().endswith(DOC_EXT)}
    if ctx.config.get("llm_mapping", True) and summaries and not all_same:
        try:
            # 규모 시험: 문서 속 표는 모델에 보내지 않는다(어차피 표준 표에 넣지 않음). 파일 300개에서 매핑 입력이 약 31만 토큰이던 일
            llm_sums = [s for s in summaries if s.source_id not in doc_ids] or summaries
            llm_rule = MappingProposal(tables=[t for t in rule.tables if t.source_id not in doc_ids]) if doc_ids else rule
            suggested = ctx.structured(MappingProposal, system=SYSTEM_PROMPT,
                                       user=llm_prompt(llm_sums, llm_rule, ctx.feedback()))
            proposal, notes = merge_with_rule(suggested, rule, summaries, dropped)
            notes = [n for n in notes if not (n.split(":")[0] in doc_ids and "LLM 제안이 없어" in n)]
            llm_used = True
        except LLMError as e:
            notes.append(f"규칙 대체로 낸 결과: LLM 제안 실패로 규칙 제안만 씀: {e}")
    review_cols: dict[str, list[str]] = {}
    if tm and (tm["same"] or tm["changed"]):
        from axagent.track import templates as tp

        proposal, review_cols = tp.apply(proposal, tm)
        notes.append(f"매핑 틀 적용: 같은 열 구성 {len(tm['same'])}개 표"
                     + (f", 열이 바뀐 표 {len(tm['changed'])}개(바뀐 열만 확인)" if tm["changed"] else ""))
    # 규모 시험: 문서(PDF, DOCX, HWPX 등) 속 표는 표준 표에 넣지 않고 지식 추출 글로 쓴다('거래처 수' 같은 칸이 고객 코드로
    # 매핑돼 가짜 고객 수천 명이 생긴 일). 데이터 표라면 데이터 담당자가 매핑 카드에서 표 종류를 고른다
    doc_tabs = [t for t in proposal.tables if t.target_table and raw_files.get(t.source_id, "").lower().endswith(DOC_EXT)]
    for t in doc_tabs:
        t.target_table = None
        t.columns, t.constants, t.question_columns, t.joins = [], [], [], None      # 쓰지 않는 표는 짝지은 칸이 없어야 함
        t.note = (t.note + " " if t.note else "") + "문서 속 표라 표준 표에 넣지 않음(지식 추출 글로 씀)"
    if doc_tabs:
        notes.append(f"문서 속 표 {len(doc_tabs)}개는 표준 표에 넣지 않음(지식 추출 글로 씀). 데이터 표라면 매핑 카드에서 표 종류를 고른다")
    # 4부(11/21): 코드가 제안을 다시 본다. 버려질 표를 묻고, 한 단계 표 잇기, 고객 코드 점검, 유형 없을 때 기본 유형
    extras = enrich(proposal, summaries, tables)
    if tm:
        extras["template"] = {"same": {k: v["file"] + " · " + v["date"] for k, v in tm["same"].items()},
                              "changed": review_cols, "none": tm["none"]}
    extras["dropped"] = dropped
    extras["duplicates"] = find_duplicates(ctx, proposal, tables)       # 규모 시험: 같은 내용 파일(한 번만 씀, 되돌릴 수 있음)
    extras["use_duplicates"] = list((ctx.get("mapping_extras") or {}).get("use_duplicates") or [])
    extras["read_summary"] = read_summary(ctx.get("read_info") or {}, ctx.get("ingest_skipped") or [], extras["duplicates"])
    issues = check_mapping(proposal, summaries)
    link = business_link_counts(proposal, tables, business_index(proposal, tables))
    # 결함 시험(11/20): 깨진 파일과 빈 파일이 어디에도 보이지 않았다. 매핑 확인 카드에 함께 보인다
    unread = [f"읽지 못한 파일: {e}" for e in (ctx.get("ingest_errors") or {}).values()]
    unread += [f"읽을 내용 없음: {w}" for w in ctx.get("ingest_warnings") or [] if "내용이 없습니다" in w]
    unread += [f"읽지 않은 파일: {x['file']} — {x['why']}" for x in ctx.get("ingest_skipped") or []]
    notes = notes + unread
    r = StepResult.next(
        f"매핑 제안 {len(proposal.tables)}개, 확인 필요 {len(issues)}개"
        + (f", 읽지 못하거나 빈 파일 {len(unread)}개" if unread else ""),
        column_summaries=[s.model_dump() for s in summaries],
        mapping=proposal,
        mapping_notes=notes,
        mapping_extras=extras,
        pseudonyms=pseudo.mapping,
        business_link_preview=link,
    )
    r.approval_summary = "열 매핑을 확인해 주세요\n" + describe_mapping(proposal, issues, notes, link, extras)
    if all_same and not issues:
        from axagent.track.templates import AUTO_BY

        r.auto_approve = AUTO_BY
        r.approval_summary = "매핑 틀과 열 구성이 같아 자동 적용함(데이터 담당자가 되돌릴 수 있음)\n" + r.approval_summary
    ref = load_refdata(ctx.config.get("assets_dir"))
    r.artifacts[card_key(ctx.step)] = mapping_card(
        proposal, summaries, issues, notes, link, ConfidenceRules.from_ref(ref), step=ctx.step, approver=roles.DATA,
        llm_used=llm_used, extras=extras).model_dump()
    return r


def _template_match(ctx: Context, summaries: list) -> dict | None:
    """9부: 모든 실행의 매핑 틀과 이 실행의 표를 맞춰 본다. 이어 붙이기·폴더 감시 실행(base_run)이나 config use_templates가 참인
    실행에서만 쓴다(새로 시작한 실행은 예전처럼 열 매핑 승인을 받는다). 되돌린 실행(no_template)은 쓰지 않는다."""
    if ctx.config.get("no_template") or not summaries:
        return None
    if not (ctx.config.get("base_run") or ctx.config.get("use_templates")):
        return None
    from axagent.track import templates as tp

    tpls = tp.all_templates(ctx.store, exclude_run=ctx.run_id)
    return tp.match(summaries, tpls) if tpls else None


def build(ctx: Context) -> StepResult:
    proposal = ctx.get("mapping", MappingProposal)
    summaries = [TableSummary.model_validate(s) for s in ctx.get("column_summaries")]
    issues = check_mapping(proposal, summaries)
    if issues:
        detail = "; ".join(f"{k}: {', '.join(v)}" for k, v in issues.items())
        raise ValueError(f"확인한 매핑에 문제가 있습니다. 고친 뒤 put과 run으로 다시 진행하세요. {detail}")
    pseudo = Pseudonymizer(ctx.get("pseudonyms") or {})
    tables = _tables(ctx)
    from axagent.ingest import dedup

    dups = [d for d in find_duplicates(ctx, proposal, tables) if d["kind"] == "표"]   # 확인한 매핑으로 다시 셈
    skip = dedup.skipped(dups)
    used = proposal.model_copy(deep=True)
    for t in used.tables:                          # 같은 내용 표는 표준 표에 한 번만(원본 표는 그대로 보관)
        if t.source_id in skip:
            t.target_table = None
    idx = business_index(used, tables)
    out, rep = build_tables(used, tables, pseudo, idx)
    # 가림기 사전. 로컬에만 저장하고 이후 모든 LLM 호출에서 자유응답 속 실제 이름, 주소, 상호를 찾는 데 쓴다
    vocab = build_vocabulary(tables, pseudo, idx)
    loop_extra = {}
    if ctx.config.get("base_run"):                # 33부: 기준 실행 사슬에 붙은 갱신 결과(없으면 예전과 똑같이)
        from axagent.track import loop

        li = loop.collect(ctx.store, ctx.config["base_run"])
        if li:
            li["applied"] = loop.apply_to_tables(li, out, vocab)
            loop_extra["loop_inputs"] = li
    artifacts = {f"table:{name}": rows for name, rows in out.items()}
    counts = ", ".join(f"{k} {len(v)}" for k, v in out.items() if v)
    # 9부: 승인된 매핑을 매핑 틀로 남긴다(다음 실행에서 같은 열 구성이면 자동 적용)
    from axagent.track.templates import make_templates

    appr = next((a for a in reversed(ctx.store.approvals(ctx.run_id)) if a["step"] == "map" and a["status"] == "approved"), None)
    artifacts["mapping_templates"] = make_templates(proposal, summaries,
                                                    approver=(appr or {}).get("decided_by") or roles.DATA)
    rep_json = rep.to_json() | {"duplicates": dups, "duplicate_skipped": sorted(skip)}
    if loop_extra:
        a = loop_extra["loop_inputs"]["applied"]
        counts += (f". 갱신 결과: 새 소식·영업 메모 {a['memos']}건을 영업 메모 표(출처 '새 소식')에, "
                   f"새 계약 거래처 {len(a['contracts'])}곳을 고객 표에")
    return StepResult.next(f"표준 테이블: {counts or '없음'}" + (f", 같은 내용 표 {len(skip)}개는 한 번만" if skip else ""),
                           **loop_extra,
                           build_report=rep_json,
                           empty_responses=rep.empty_responses,
                           pseudonyms=pseudo.mapping, vocabulary=vocab.to_json(), **artifacts)


def profile(ctx: Context) -> StepResult:
    ref = load_refdata(ctx.config.get("assets_dir"))
    tables = {name: ctx.get(f"table:{name}") or [] for name in TABLES}
    margin = ref.assumptions_by_item.get(A.PRINT_MARGIN)
    res = build_profiles(
        tables,
        link_threshold=ref.th.ratio(K.LINK_RATE),
        holdout_share=ref.th.ratio(K.HOLDOUT_SHARE),
        eval_start=ctx.config.get("eval_start") or ctx.get("eval_start"),
        print_margin=margin.value if margin else None,
    )
    artifacts = {f"train:{k}": v for k, v in res.train.items()} | {f"eval:{k}": v for k, v in res.eval.items()}
    if ctx.get("loop_inputs"):      # 33부: 회차 사이 새 소식 메모는 진단 입력(평가 기간 날짜여도 학습 쪽. 평가는 회차 응답으로)
        moved = [m for m in artifacts.get("eval:sales_memos") or [] if m.get("source") == "새 소식"]
        if moved:
            artifacts["eval:sales_memos"] = [m for m in artifacts["eval:sales_memos"] if m.get("source") != "새 소식"]
            artifacts["train:sales_memos"] = list(artifacts.get("train:sales_memos") or []) + moved
    r = StepResult.next(
        ", ".join(f"{p.customer_type} {p.mode}" for p in res.profiles),
        data_profiles=[p.model_dump(mode="json") for p in res.profiles],
        period_split=res.split.model_dump(mode="json"),
        profile_warnings=res.warnings,
        **artifacts,
    )
    est = _estimate(ctx, ref, res.train)
    r.artifacts["run_estimate"] = est.to_json()
    lines = [describe_profiles(res)]
    if (link := describe_business_link((ctx.get("build_report") or {}).get("business_link") or {})):
        lines.append(f"- {link}")
    lines += describe_estimate(est)
    # 사각지대 신호 중 이 데이터로 계산할 수 있는 것 (3단계에서 쓸 수 없는 신호는 평균에서 뺀다)
    signals = signal_availability(res.train.get("responses") or [], res.train.get("sales_memos") or [],
                                  customers=tables.get("customers") or [],
                                  profiles=[p.model_dump(mode="json") for p in res.profiles])
    r.artifacts["signal_availability"] = signals
    if signals:
        lines.append("- 사각지대 신호 (거래처 유형별로 쓸 신호, 데이터에 없는 신호는 평균에서 뺌)")
        lines += [f"    {x}" for x in describe_availability(signals)]
    r.approval_summary = "\n".join(lines)
    r.artifacts[card_key(ctx.step)] = profile_card(
        res, est, ConfidenceRules.from_ref(ref), step=ctx.step, approver=roles.DATA, business_link=link,
        signals=signals).model_dump()
    return r


def _estimate(ctx: Context, ref, train: dict[str, list[dict]]):
    """남은 단계의 예상 호출 수와 비용. 상한을 넘을 것 같으면 승인 화면에 [확인 필요]로 알린다."""
    s = Settings()
    llm = ctx.llm
    model = llm.resolve("cause_coding")[0] if hasattr(llm, "resolve") else s.resolved_model
    spent = llm.spent(ctx.run_id) if hasattr(llm, "spent") else (0, 0.0)
    deep = ref.th.int(K.DEEP_CAP)
    return estimate_run(
        n_tables=len(ctx.get("raw_tables") or {}),
        text_items=[it.text for it in collect_items(train.get("responses") or [], train.get("sales_memos") or []).items],
        doc_chars=[len(t) for t in (ctx.get("raw_texts") or {}).values()],
        model=model, batch_size=s.cause_batch_size, deep_cap=deep, max_turns=s.max_agent_turns,
        max_revisions=ref.th.int(K.MAX_REVISIONS),
        max_calls=getattr(llm, "max_calls_per_run", None) or s.max_calls_per_run,
        max_cost=getattr(llm, "max_cost_per_run", None) or s.max_cost_per_run,
        max_concurrency=getattr(llm, "max_concurrency", s.max_concurrency),
        rpm=s.rpm_limit, tpm=s.tpm_limit, price_override=s.price_override, already_spent=spent,
    )


DOC_EXT = (".hwp", ".hwpx", ".docx", ".pdf", ".pptx")


def _documents(ctx: Context) -> dict[str, str]:
    """지식 추출에 쓸 문서 글. 문서 본문과, 매핑에서 '쓰지 않음'으로 둔 문서 속 표."""
    from axagent.knowledge.extract import table_text

    from axagent.ingest import dedup

    ex = ctx.get("mapping_extras") or {}
    keep = set(ex.get("use_duplicates") or [])
    same = dedup.skipped([{**d, "kept": d.get("kept") or d["file"] in keep} for d in ex.get("duplicates") or []
                          if d["kind"] == "문서"])
    docs = {f: t for f, t in (ctx.get("raw_texts") or {}).items() if t.strip() and f not in same}   # 같은 내용 문서는 한 번만
    mapping = ctx.get("mapping", MappingProposal)
    unused = {t.source_id for t in mapping.tables if t.target_table is None} if mapping else set()
    for sid, d in (ctx.get("raw_tables") or {}).items():
        if d.get("file") in same:                  # 같은 내용 문서의 표도 한 번만(원본 문서 쪽 표로 들어감)
            continue
        if sid in unused and str(d.get("file", "")).lower().endswith(DOC_EXT):
            docs[d["file"]] = (docs.get(d["file"], "") + "\n\n" + table_text(d["columns"], d["rows"], d["source"])).strip()
    return docs


def knowledge(ctx: Context) -> StepResult:
    """지식 추출 (M11). 학습 기간 자료만 쓰고, 기간을 확인할 수 없는 항목은 표시해 사람이 본다."""
    from datetime import date as _date

    from axagent.knowledge.extract import (
        ExtractChunk, assign_period, doc_date, extract, period_of_text, split_chunks, split_holdout, system_prompt,
    )
    from axagent.review.cards import knowledge_card

    docs = _documents(ctx)
    unread = {f: e for f, e in (ctx.get("ingest_errors") or {}).items() if f.lower().endswith(DOC_EXT)}
    table_lost = sorted(f for f, i in (ctx.get("read_info") or {}).items() if i.get("table_lost"))
    if not docs and not unread:
        return StepResult.go("knowledge_finalize", "문서가 없어 지식 추출을 건너뜀", knowledge_items=[],
                             knowledge_stats={"documents": 0})
    ref = load_refdata(ctx.config.get("assets_dir"))
    s = Settings()
    split = ctx.get("period_split") or {}
    eval_start = _date.fromisoformat(split["eval_start"]) if split.get("eval_start") else None
    masker = ctx.masker()
    doc_dates = {f: doc_date(t, f) for f, t in docs.items()}
    chunks = []
    for i, (f, text) in enumerate(sorted(docs.items()), start=1):
        # 기간이 같은 절끼리만 한 조각으로 잇는다
        for c in split_chunks(f, text, i, period_of=lambda body, f=f: period_of_text(body, doc_dates[f], eval_start)):
            c.masked = masker.mask_text(c.text)
            chunks.append(c)
    assign_period(chunks, doc_dates, eval_start)
    res = extract(chunks, call=lambda system, user: ctx.structured(ExtractChunk, system=system, user=user),
                  system=system_prompt(ref.cause_codes, ref.actions), codebook={c.code_id for c in ref.cause_codes},
                  action_ids={a.action_id for a in ref.actions}, eval_start=eval_start,
                  cached=ctx.get("knowledge_raw") or {}, max_workers=getattr(ctx.llm, "max_concurrency", 4),
                  feedback=ctx.feedback())
    if split.get("evaluation_method") == "사례 분리":
        split_holdout(res.items, ref.th.ratio(K.HOLDOUT_SHARE), seed=run_seed(ctx))
    notes = [f"문서 날짜: " + ", ".join(f"{f} {d.isoformat() if d else '없음'}" for f, d in sorted(doc_dates.items()))]
    if eval_start:
        notes.append(f"평가 시작일 {eval_start.isoformat()} 이후 조각 {res.stats.get('eval_chunks', 0)}개는 부르지 않고 뺌")
    if res.stats.get("failed_chunks"):
        notes.append(f"[확인 필요] 호출에 실패한 조각 {res.stats['failed_chunks']}개")
    stats = {**res.stats, "documents": len(docs)}
    r = StepResult.next(
        f"문서 {len(docs)}개, 조각 {len(chunks)}개, 항목 {len(res.items)}개 (호출한 조각 {res.stats.get('called_chunks', 0)}, "
        f"저장된 답을 쓴 조각 {res.stats.get('reused_chunks', 0)})",
        knowledge_items=[it.model_dump() for it in res.items], knowledge_raw=res.raw, knowledge_stats=stats,
        knowledge_chunks=[{"id": c.id, "file": c.file, "heading": c.heading, "offset": c.offset,
                           "date": c.date.isoformat() if c.date else None, "date_source": c.date_source,
                           "period": c.period, "chars": len(c.text)} for c in chunks],
    )
    card = knowledge_card(res.items, stats, len(docs), step=ctx.step, approver=roles.SALES,
                          seed=run_seed(ctx), n_random=min(10, ref.th.int(K.HUMAN_LABELS)),
                          notes=notes, unread=unread, table_lost=table_lost)
    r.artifacts[card_key(ctx.step)] = card.model_dump()
    r.approval_summary = "지식 추출을 확인해 주세요\n" + "\n".join(
        [f"- [읽지 못한 문서] {f}: {e[:120]}" for f, e in unread.items()]
        + [f"- [표 내용 빠짐] {f} (hwp5txt로 읽음)" for f in table_lost]
        + [f"- {m.label}: {m.value}" for m in card.metrics] + [f"- {n}" for n in notes]
        + [f"- [{j.group}] {j.number} {j.subject[:50]} | {j.proposal[:60]}" for j in card.judgments[:30]])
    return r


def knowledge_finalize(ctx: Context) -> StepResult:
    """사람이 고친 포함과 제외(knowledge_overrides)를 반영하고 사례집을 만든다."""
    from axagent.knowledge.extract import KnowledgeItem, apply_overrides, library

    ref = load_refdata(ctx.config.get("assets_dir"))
    items = [KnowledgeItem.model_validate(x) for x in ctx.get("knowledge_items") or []]
    errors = apply_overrides(items, ctx.get("knowledge_overrides") or {})
    if errors:
        raise ValueError("knowledge_overrides를 고쳐 주세요. " + "; ".join(errors))
    lib = library(items, ref.actions)
    return StepResult.next(
        f"사례 {len(lib['cases'])}건(평가용으로 뗀 {len(lib['holdout'])}건 제외), 문항 {len(lib['questions'])}개, "
        f"문체 후보 {len(lib['style_candidates'])}개, 새 액션 후보 {len(lib['new_actions'])}개",
        knowledge_items=[it.model_dump() for it in items], case_library=lib, cases=lib["cases"],
        cases_holdout=lib["holdout"], company_questions=lib["questions"], style_candidates=lib["style_candidates"])


def responses(ctx: Context) -> StepResult:
    """응답 테이블 (M5). 같은 형식, 품질 필터, 회차별 누적. 이후 단계는 train:responses_clean을 본다."""
    ref = load_refdata(ctx.config.get("assets_dir"))
    book = ResponseBook()
    if hist := ctx.config.get("history_run"):
        book = ResponseBook.load(lambda k: ctx.store.get(hist, k))
        ctx.log(f"이전 실행 {hist}의 회차 {', '.join(book.order) or '없음'} 위에 쌓음")
    res = prepare_responses(
        ctx.get("table:responses") or [],
        empty_rows=ctx.get("empty_responses") or [],
        devices=ctx.get("table:devices") or [],
        customers=ctx.get("table:customers") or [],
        rules=QualityRules.from_ref(ref),
        region_question=ctx.config.get("region_question"),
    )
    replaced = [rd.round for rd in res.rounds if book.add(rd)]
    notes = list(res.notes)
    if replaced and ctx.config.get("history_run"):
        notes.append(f"이전 실행에 있던 회차 {', '.join(replaced)}는 이번 자료로 바꿈")
    eval_rounds = set((ctx.get("period_split") or {}).get("eval_rounds") or [])
    train_rounds = [r for r in book.order if r not in eval_rounds]
    summary = describe_book(book, notes, eval_rounds)
    flags = book.flags()
    return StepResult.next(
        f"회차 {len(book.order)}개, 통과 제출 {sum(book.rounds[r].stats['passed'] for r in book.order)}개, "
        f"걸린 제출 {len(flags)}개",
        **book.artifacts(),
        response_flags=flags,
        response_notes=notes,
        response_summary=summary,
        **{"train:responses_clean": book.rows(train_rounds), "eval:responses_clean": book.rows(eval_rounds)},
    )


def _reuse_base_codes(ctx: Context, col: Any) -> list[dict]:
    """이어 붙이기 실행(config base_run): 기준 실행의 확정 원인 코딩에서 글 ID와 글이 같은 항목은 그대로 쓰고 col.items에서 뺀다."""
    base = ctx.config.get("base_run")
    if not base:
        return []
    prev = {(x.get("item_id"), x.get("text")): x for x in ctx.store.get(base, "cause_codes") or [] if x.get("item_id")}
    from axagent.track import loop

    pre = loop.prefilled_codes(ctx.get("loop_inputs"))     # 33부: 갱신 때 붙인 원인 코드(새 소식 글 ID)는 다시 부르지 않음
    keep, out = [], []
    for it in col.items:
        hit = prev.get((it.item_id, it.text))
        if not hit and it.item_id in pre:
            hit = {**pre[it.item_id], "text": it.text, "customer_type": it.customer_type, "kind": it.kind}
        (out.append(hit) if hit else keep.append(it))
    col.items = keep
    return out


def cause_coding(ctx: Context) -> StepResult:
    """원인 코딩 (M6). 묶어서 동시에 부르고, 코드로 검사한 뒤 일부를 사람에게 보인다."""
    ref = load_refdata(ctx.config.get("assets_dir"))
    s = Settings()
    masker = ctx.masker()          # 동시 호출 전에 한 번 만들어 둔다
    train = ctx.get("train:responses_clean")
    if train is None:
        raise ValueError("train:responses_clean이 없습니다. responses 단계(M5)를 먼저 거쳐야 합니다")
    bank = ChoiceBank(ctx.get("table:question_bank") or [])
    col = collect_items(train, ctx.get("train:sales_memos") or [], ctx.get("table:customers") or [], masker=masker,
                        bank=bank or None)
    interview = interview_results(ctx.get("interview_codes") or [], ref.cause_codes)
    flags = ctx.get("response_flags") or []
    extra = [f"품질 필터에 걸린 제출 {len(flags)}개는 원인 코딩에서 뺌"] if flags else []
    if col.choice_rows:
        extra.append(f"선택지 코드표 문항의 답 {col.choice_rows}개 중 원인 선택지를 고른 {len(col.choices)}개는 코드가 "
                     "바로 분류함(LLM 안 씀). '기타'에 쓴 글만 LLM이 분류")
    if col.skipped:
        extra.append(f"분류할 내용이 없는 답 {col.skipped}개(없음, 모름 등)는 뺌")
    reused = _reuse_base_codes(ctx, col)            # 9부 이어 붙이기: 기준 실행에서 이미 코딩한 같은 글은 다시 부르지 않음
    if reused:
        extra.append(f"기준 실행에서 이미 코딩한 같은 글 {len(reused)}개는 그 결과를 씀(새 글만 코딩)")
    if not col.items and reused:
        return StepResult.go("cause_finalize", f"새 글이 없어 기준 실행의 원인 코딩 {len(reused)}개를 그대로 씀",
                             cause_codes_draft=[r.model_dump() for r in col.choices + interview] + reused,
                             cause_run={"items": 0, "calls": 0, "choices": len(col.choices), "reused": len(reused)},
                             cause_review_index={}, cause_review_sample=[])
    if not col.items:
        return StepResult.go("cause_finalize", "분류할 글이 없어 원인 코딩을 건너뜀"
                             + (f" (고른 선택지 {len(col.choices)}개는 코드표로 분류)" if col.choices else ""),
                             cause_codes_draft=[r.model_dump() for r in col.choices + interview],
                             cause_run={"items": 0, "calls": 0, "choices": len(col.choices)},
                             cause_review_index={}, cause_review_sample=[])
    llm = ctx.llm
    base_in, base_out = TOKENS["cause_coding_base"]
    workers, why = suggest_concurrency(getattr(llm, "max_concurrency", s.max_concurrency), s.rpm_limit, s.tpm_limit,
                                       base_in + base_out + TOKENS["cause_coding_item"][1] * s.cause_batch_size, 20)
    run = code_items(
        col.items,
        call=lambda schema, system, user: ctx.structured(schema, system=system, user=user),
        codebook=ref.cause_codes, batch_size=s.cause_batch_size, max_workers=workers, feedback=ctx.feedback(),
    )
    ctx.log(f"원인 코딩 묶음 {run.stats['batches']}개, 동시 {workers} ({why})")
    coded = expand_same_text(run.results, col.items) + interview
    need, sample = review_sets(coded, ref.th.int(K.HUMAN_LABELS), seed=run_seed(ctx))   # 고른 선택지는 사람 확인에서 뺌
    # 고른 선택지 결과를 앞에 둔다(같은 응답의 '기타' 글 결과가 뒤에서 글 ID 사전을 차지하게)
    results = col.choices + coded
    r = StepResult.next(
        f"글 {len(coded)}개, 호출 {run.stats['calls']}번, 확인 필요 {len(need)}개"
        + (f", 고른 선택지 {len(col.choices)}개는 코드표로 분류" if col.choices else "")
        + (f", 기준 실행 결과를 쓴 글 {len(reused)}개" if reused else ""),
        cause_codes_draft=[x.model_dump() for x in results] + reused,
        cause_run={**run.stats, "model_notes": run.notes, "concurrency": workers, "choices": len(col.choices)},
        cause_review_index=review_index(need, sample),
        cause_review_sample=sample,
    )
    from axagent.sectors import enabled as sectors_on

    if sectors_on(ctx.config):                      # 24부: 개인 고객 사용 상황(사람 확인은 이 원인 코딩 승인에 함께)
        from axagent.sectors import step as sst

        occ, occ_notes = sst.occasions(ctx, col.items)
        r.artifacts["occasion_codes"] = occ
        extra = extra + occ_notes
    r.approval_summary = describe_coding(results, run, col, ref.cause_codes, need, sample, extra=extra)
    r.artifacts[card_key(ctx.step)] = cause_card(results, run, col, ref.cause_codes, need, sample, step=ctx.step,
                                                 approver=roles.SALES, extra_notes=extra).model_dump()
    return r


def cause_finalize(ctx: Context) -> StepResult:
    """사람이 고친 코드(cause_overrides)를 반영하고 원인 집계, 새 코드 후보, 급한 응답을 만든다."""
    ref = load_refdata(ctx.config.get("assets_dir"))
    results = [CauseResult.model_validate(x) for x in ctx.get("cause_codes_draft") or []]
    final, changed = apply_overrides(results, ctx.get("cause_overrides") or {}, ctx.get("cause_review_index") or {},
                                     ref.cause_codes)
    sample = ctx.get("cause_review_sample") or []
    accuracy = (len(sample) - len(changed & set(sample))) / len(sample) if sample else None
    review = {"sample": len(sample), "changed_in_sample": len(changed & set(sample)), "changed_total": len(changed),
              "accuracy": accuracy, "accuracy_threshold": ref.th.ratio(K.CONFIRM_ACCURACY)}
    msg = f"원인 코드 {len(final)}건 확정, 사람이 고친 글 {len(changed)}개"
    if accuracy is not None:
        msg += f", 무작위 확인 정확도 {accuracy * 100:.0f}%"
    return StepResult.next(
        msg,
        cause_codes=[x.model_dump() for x in final],
        cause_frequency=frequency(final),
        cause_candidates=new_code_candidates(final),
        cause_urgent=[x.model_dump() for x in final if x.urgent],
        cause_review=review,
    )


def _sectors_on(cfg: dict) -> bool:
    from axagent.sectors import enabled

    return enabled(cfg)


def sectors_step(ctx: Context) -> StepResult:
    """섹터와 세부 업종 (11/23 24부, 사람 승인 없음). 실행 설정 sectors가 켜진 실행에서만 돈다(꺼져 있으면 건너뜀).
    분류(열, AI, 가상), 구매 단계, 업종·섹터·전체 지수, 거래처의 업종 흐름 뺀 변화."""
    from axagent.sectors import step as sst

    out = sst.run(ctx)
    return StepResult.next(" · ".join(out["sector_log"][-2:]), **out)


def analyze(ctx: Context) -> StepResult:
    """사각지대 점수와 요약 목록 (M7). 학습 기간 자료만 쓴다."""
    ref = load_refdata(ctx.config.get("assets_dir"))
    rules = BlindSpotRules.from_ref(ref)
    book = ResponseBook.load(ctx.get)
    eval_rounds = set((ctx.get("period_split") or {}).get("eval_rounds") or [])
    train_rounds = [r for r in book.order if r not in eval_rounds]
    causes = ctx.get("cause_codes") or []
    extra = None
    from axagent.sectors import enabled as sectors_on

    # 26부: Olist 검증에서 '효과 없음'(docs/archive/백테스트_Olist.md)이라 기본은 위험 점수에 넣지 않고 화면 정보로만 보인다.
    # 실행 설정 sector_signal_in_score가 참일 때만 넣는다(본선 실데이터로 다시 검증해 효과가 있을 때)
    if sectors_on(ctx.config) and ctx.config.get("sector_signal_in_score") and ctx.get("sector_adjusted"):
        extra = {c: {"signal": a["signal"], "reason": (f"업종 흐름 뺀 변화 {a['adjusted'] * 100:+.0f}% ({a['basis']}"
                                                       + (f", {a['kind']}" if a.get("kind") else "") + ")")}
                 for c, a in ctx.get("sector_adjusted").items() if a.get("adjusted") is not None}
    res = compute_blindspots(
        book, train_rounds, rules, customers=ctx.get("table:customers") or [], cause_results=causes,
        orders=ctx.get("train:orders") or [], devices=ctx.get("train:devices") or [],
        device_links=ctx.get("table:device_links") or [], memos=ctx.get("train:sales_memos") or [],
        profiles=ctx.get("data_profiles") or [], interview_missing=ctx.get("interview_missing") or [],
        extra_signals=extra,
    )
    # 새 위험 점수(11/21 6부)와 후보 고르기(11/21 가): 학습 기간 안에서만 나눠 비교한다. 학습 조건 미달이면 아무것도 바꾸지 않는다
    from axagent.analysis.backtest import pipeline_risk

    th = ref.th
    risk_info = pipeline_risk(
        {"orders": ctx.get("train:orders") or [], "devices": ctx.get("train:devices") or [],
         "device_links": ctx.get("table:device_links") or [], "responses": ctx.get("train:responses") or [],
         "customers": ctx.get("table:customers") or [], "sales_memos": ctx.get("train:sales_memos") or []},
        res.rows, rules, eval_months=th.int(K.BT_EVAL_MONTHS), drop=rules.metric_drop, l2=th.num(K.RISK_L2),
        min_accounts=th.int(K.RISK_MIN_ACCOUNTS), min_positives=th.int(K.RISK_MIN_POSITIVES),
        mode=th.risk_mode(), min_orders=th.int(K.BT_MIN_ORDERS))
    li = ctx.get("loop_inputs")
    loop_log = None
    if li:                                          # 33부: 계약 해지는 거래 멈춤, 해지 예고는 후보 점수 가중치
        from axagent.analysis.blindspot import rank_key
        from axagent.track import loop

        loop_log = loop.apply_to_rows(li, res.rows, th)
        res.rows.sort(key=rank_key)
    # 드러난 문제(원인 코드 글과 매출 하락)는 코드가 바로 처방으로 보내고, 사각지대 후보에서는 뺀다
    known = known_problems(res.rows, causes, rules.metric_drop)
    stopped = set((li or {}).get("terminated") or {})
    for c in stopped:
        known.pop(c, None)
    cands = pick_candidates(res.rows, rules, seed=run_seed(ctx), exclude=set(known) | stopped)
    if stopped:
        cands["excluded_known"] = sorted(set(cands["excluded_known"]) - stopped)
        cands["terminated"] = sorted(stopped)
        cands["rule"] += f", 계약 해지 {len(stopped)}곳은 처방 대상에서 뺌"
    cands["known"] = known
    summary = summary_list(res, book, cause_results=causes, profiles=ctx.get("data_profiles") or [])
    return StepResult.next(
        describe_blindspots(res, cands),
        # 새 위험 점수가 없으면(학습 조건 미달) risk 칸을 넣지 않아 예전과 같은 모양으로 남긴다
        blindspots=[{k: v for k, v in r.model_dump(mode="json").items() if not (k == "risk" and v is None)}
                    for r in res.rows],
        deep_candidates=cands,
        summary_list=summary,
        analysis_notes=res.notes,
        risk_model=risk_info,
        **({"loop_applied": loop_log} if loop_log is not None else {}),
    )


ORCH_NO_AGENT = "가상 모델 모드라 에이전트 대신 규칙으로 돌림(실제 API를 부르지 않음)"


def breakthrough(ctx: Context) -> StepResult:
    """사례 조사 (11/22 밤 8부). 묶음마다 시장 사례(방안 1)와 회사 안 회복 사례(방안 2). 실패해도 멈추지 않고 '사례 조사 실패'로 둔다.
    가상 모델이면 시장 사례는 조사하지 않는다('가상 모드라 시장 사례 조사를 하지 않음', 가짜 링크를 만들지 않음)."""
    import time as _time

    from axagent.cases.step import STEP_FAILED, run_cases, summarize

    ref = load_refdata(ctx.config.get("assets_dir"))
    t0 = _time.perf_counter()
    try:
        base = ctx.config.get("base_run")
        out = run_cases(store=ctx.store, run_id=ctx.run_id, get=ctx.get, llm=ctx.llm, ref=ref,
                        rules=BlindSpotRules.from_ref(ref), masker=ctx.masker(),
                        base=ctx.store.get(base, "breakthrough") if base else None,
                        market=ctx.config.get("cases_market", True) is not False)
    except Exception as e:      # 이 단계가 실패해도 파이프라인은 멈추지 않는다
        out = {"status": STEP_FAILED, "error": f"{type(e).__name__}: {str(e)[:200]}", "groups": [], "investigate": [],
               "market": {}, "internal": {}}
        return StepResult.next(f"{STEP_FAILED}: {out['error']}", breakthrough=out)
    r = StepResult.next(f"{summarize(out)} · {_time.perf_counter() - t0:.1f}초", breakthrough=out)
    from axagent.cases import knowhow as khm

    if khm.is_on(ref.th):                        # 36부: 고객 노하우 답 읽기(스위치가 켜졌을 때만)
        kh = _read_knowhow(ctx, ref)
        if kh is not None:
            r.artifacts["knowhow_cases"], r.artifacts["knowhow_read_log"] = kh
            r.message += f" · 고객 노하우 {len(kh[0])}곳 읽음"
    return r


def _read_knowhow(ctx: Context, ref: Any) -> tuple[list[dict], dict] | None:
    """이번 실행 응답 표의 회복 방법 문항(RK1, RK2) 답을 회복 방법 코드로. 자유응답은 경계 층을 거치는 모델 호출(실패하면 규칙)."""
    from axagent.cases import knowhow as khm

    rows = [x for x in ctx.get("table:responses") or [] if str(x.get("question_id") or "") in (khm.Q1_ID, khm.Q2_ID)]
    if not rows:
        return None
    base = ctx.config.get("base_run")
    found = khm.find(ctx.store, base, ref) if base else {"accounts": []}
    groups = {a["code"]: a for a in found.get("accounts") or []}
    custs = {str(c.get("customer_code")): c for c in ctx.get("table:customers") or []}
    causes = {c: a.get("cause_codes") or [] for c, a in groups.items()}
    cases, log = khm.read_answers(rows, book=khm.methods(ctx.config.get("assets_dir")), masker=ctx.masker(),
                                  call=lambda schema, system, user: ctx.structured(schema, system=system, user=user,
                                                                                    task="knowhow"),
                                  customers=custs, causes=causes, groups=groups, run_id=ctx.run_id)
    return cases, log


class ThreeLines(BaseModel):
    lines: list[str]


CHANGES_SYS = ("영업 팀장에게 지난번과 달라진 점을 세 줄로 알린다. 아래 목록에 있는 사실과 숫자만 쓴다. 원인을 단정하거나 약속하지 않는다. "
               "목록을 그대로 옮기지 말고 영업 팀장이 바로 이해하는 문장으로 쓴다(예: '기업과 제휴처 B-202의 매출 지표가 -58%로 새로 "
               "위험해졌어요'). 원인은 이름을 함께 쓰고 코드만 쓰지 않는다. 한 줄 50자 안팎.")


def changes(ctx: Context) -> StepResult:
    """달라진 점 (11/22 밤 9부). 이어 붙이기 실행(base_run)에서만. 숫자는 코드가 세고, AI는 목록만 받아 세 줄을 쓴다.
    요약 속 숫자가 목록에 없으면 막고 목록만 보인다. 가상 모델이면 요약을 쓰지 않는다."""
    from axagent.track import changes as tc

    ref = load_refdata(ctx.config.get("assets_dir"))
    th = ref.th
    base = ctx.config.get("base_run")
    ch = tc.compute(lambda k: ctx.store.get(base, k), ctx.get, drop=BlindSpotRules.from_ref(ref).metric_drop,
                    recover_gap=th.ratio(K.CHANGE_RECOVER_GAP), rank_jump=th.num(K.CHANGE_RANK_JUMP))
    ch["base_run"] = base
    from axagent.decide.prescribe import Assumptions
    from axagent.track import loop

    own = loop.measure_round(ctx.store, base, ctx.get, ch, ref, Assumptions(ref, ctx.config.get("assumption_overrides")),
                             run=ctx.run_id, round_=(ctx.get("summary_list") or {}).get("diagnosis_round"))
    facts = tc.fact_lines(ch, {c.code_id: c.name for c in ref.cause_codes})
    ch["facts"] = facts
    ch["summary"] = None
    if facts and getattr(ctx.llm, "can_web_search", False):
        try:
            out = ctx.structured(ThreeLines, system=CHANGES_SYS, user="달라진 점 목록\n" + "\n".join(f"- {f}" for f in facts),
                                 task="changes")
            text = "\n".join(out.lines[:3])
            ok, bad = tc.numbers_ok(text, facts)
            ch["summary"] = {"lines": out.lines[:3], "blocked": not ok, "why": f"목록 밖 숫자 {bad}" if not ok else ""}
        except LLMError as e:
            ch["summary"] = {"lines": [], "blocked": True, "why": f"모델 실패: {str(e)[:120]}"}
    extra = {"rx_outcome_cases": own} if own is not None else {}     # 33부: 실행한 처방의 다음 회차 판정(우리 처방 결과)
    return StepResult.next(f"기준 실행 {base}과 비교: {tc.one_line(ch)}"
                           + (f". 우리 처방 결과 {len(own)}건(성공 {sum(c['result'] == '성공' for c in own)}, "
                              f"실패 {sum(c['result'] == '실패' for c in own)}, 모름 {sum(c['result'] == '모름' for c in own)})"
                              if own else ""), changes=ch, **extra)


def _orchestrator_mode(ctx: Context, s: Settings) -> tuple[str, str]:
    """(모드, 바꾼 이유). 기본은 공급자가 openai면 에이전트, 가상 모델이면 규칙. config의 orchestrator가 우선하지만,
    에이전트 모델을 만들 수 없는 공급자(가상 모델)면 'agent'를 줘도 규칙으로 돌린다(11/21 실제 키로 2번 나간 일 뒤)."""
    from axagent.llm.demo import DEMO

    from axagent.llm.client import REPLAY

    forced = ctx.config.get("orchestrator")
    if forced == "rules":
        return "rules", ""
    if ctx.config.get("llm_provider") == REPLAY:      # 응답 캐시 재생: 저장한 에이전트 결과를 쓴다(없고 키도 없으면 묶음마다 규칙)
        return "agent", ""
    can = bool(getattr(ctx.llm, "can_run_agents", False))
    if forced == "agent":
        return ("agent", "") if can else ("rules", ORCH_NO_AGENT)
    if ctx.config.get("llm_provider") == DEMO or s.provider != "openai" or not can:
        return "rules", ""
    return "agent", ""


def orchestrator_inputs(get: Callable[[str], Any], masker: Any, ref: Any) -> Any:
    """오케스트레이터 입력 자료(DecideData). get은 실행 산출물을 읽는 함수(회차 실행은 ctx.get, 32부 갱신 넘기기는 기준 실행)."""
    from axagent.decide.evidence import EvidenceIndex
    from axagent.decide.orchestrator import build_data

    book = ResponseBook.load(get)
    eval_rounds = set((get("period_split") or {}).get("eval_rounds") or [])

    def rows_of(rounds):
        return [x for r in rounds for x in book.rounds[r].rows + book.rounds[r].flagged_rows]

    train = {"responses": rows_of([r for r in book.order if r not in eval_rounds]),
             "sales_memos": get("train:sales_memos") or [], "orders": get("train:orders") or [],
             "devices": get("train:devices") or []}
    ev = {"responses": rows_of([r for r in book.order if r in eval_rounds]),
          "sales_memos": get("eval:sales_memos") or [], "orders": get("eval:orders") or [],
          "devices": get("eval:devices") or []}
    links = get("table:device_links") or []
    idx = EvidenceIndex.build(train=train, eval=ev, customers=get("table:customers") or [], device_links=links,
                              masker=masker, bank=ChoiceBank(get("table:question_bank") or []))
    summary = get("summary_list") or {}
    data = build_data(blindspots=get("blindspots") or [], candidates=get("deep_candidates") or {},
                      summary=summary, index=idx, train=train, diag_round=summary.get("diagnosis_round"),
                      consent_rows=get("table:consent") or [], cause_results=get("cause_codes") or [],
                      ref=ref, cases=get("cases") or [], device_links=links)
    data.market_cases = get("breakthrough") or {}   # 사례 조사(8부): 에이전트 도구 '사례 보기(묶음)'가 읽음

    return data


def orchestrate(ctx: Context) -> StepResult:
    """오케스트레이터 (M8). 결정 뒤 승인은 두지 않고 회차 진행판에서 결정 목록을 읽기 전용으로 보인다."""
    from axagent.boundary.guard import Guard
    from axagent.decide.evidence import EvidenceIndex
    from axagent.decide.orchestrator import (
        DEEP, ToolLog, build_data, code_decisions, drop_type_mismatch, estimate_full_scale, hypothesis_candidates, make_ask,
        make_batches, fill_d3, run_batch, watch_split,
    )
    from axagent.llm.budget import TOKENS, call_cost, run_parallel

    ref = load_refdata(ctx.config.get("assets_dir"))
    s = Settings()
    masker = ctx.masker()
    data = orchestrator_inputs(ctx.get, masker, ref)
    from axagent.cases import knowhow as khm

    if khm.is_on(ref.th):                           # 36부: 고객 노하우(스위치가 켜졌을 때만, 사례 보기 도구가 읽음)
        data.knowhow = khm.by_cause(khm.cases_for(ctx.store, ctx.run_id), ref.th)
    by_code = code_decisions(data)          # 드러난 문제는 코드가 바로 처방 확정
    drop_type_mismatch(by_code, ref)
    if not data.candidates and not data.segments:
        return StepResult.next(f"코드 판단 {len(by_code)}건, 오케스트레이터에 넘길 후보 없음",
                               orchestrator_decisions=[f.model_dump() for f in by_code],
                               orchestrator_log={"code_decided": len(by_code)}, hypothesis_candidates=[])
    mode, mode_note = _orchestrator_mode(ctx, s)
    batches = make_batches(data, s.orchestrator_batch_size, seed=run_seed(ctx))
    log = ToolLog()
    model_name, effort = ctx.llm.resolve("orchestrate") if hasattr(ctx.llm, "resolve") else (s.resolved_model, None)
    model_name = ctx.config.get("orchestrator_model") or model_name
    asker = None
    if mode == "agent":
        def agent_model():      # 호출마다 새 클라이언트 (이벤트 루프마다 하나). 공통 클라이언트(LLM 계층)만 만든다
            return ctx.llm.agent_model(model_name)
        guard = Guard(ref.banned)

        def asker(b):
            return make_ask(data, masker=masker, guard=guard, llm=ctx.llm, run_id=ctx.run_id, model=agent_model,
                            model_name=model_name, effort=effort, max_turns=s.max_agent_turns, log=log, batch=b.no,
                            price_override=s.price_override)

    t0 = time.perf_counter()
    results = run_parallel(lambda b: run_batch(b, data, ask=asker(b) if asker else None, log=log), batches,
                           max_workers=getattr(ctx.llm, "max_concurrency", s.max_concurrency))
    for r in results:
        if isinstance(r, Exception):
            raise r
    finals = by_code + [f for r in results for f in r.finals]
    dropped_types = drop_type_mismatch(finals, ref)   # 고객 유형에 쓰지 않는 원인 코드(원인 코딩 '유형 불일치')는 뺀다
    filled = fill_d3(finals, data)              # 묶음마다 나눈 몫이 남으면 보류된 곳을 순위대로 채운다
    metas = [r.log for r in results]
    calls = sum(m["model_calls"] for m in metas)
    cost = round(sum(m["cost"] for m in metas), 4)
    ai_batches = [m for m in metas if m["mode"] == "AI"]
    per_batch = (sum(m["model_calls"] for m in ai_batches) / len(ai_batches)) if ai_batches else 3.0
    per_call = (cost / calls) if calls else call_cost(model_name, *TOKENS["orchestrator_turn"][:1], 0,
                                                      TOKENS["orchestrator_turn"][1], s.price_override)
    estimate = estimate_full_scale(cap=ref.th.int(K.DEEP_CAP), multiple=ref.th.num(K.CANDIDATE_MULTIPLE),
                                   random_share=ref.th.ratio(K.RANDOM_SHARE), segments=len(data.segments),
                                   batch_size=s.orchestrator_batch_size, calls_per_batch=per_batch,
                                   cost_per_call=per_call)
    status = Counter(f.status for f in finals)
    actions = Counter(f.action or f.status for f in finals)
    log_out = {"mode": "AI" if mode == "agent" else "규칙", "model": model_name if mode == "agent" else None,
               "effort": effort if mode == "agent" else None, "batches": metas, "model_calls": calls, "cost": cost,
               "seconds": round(time.perf_counter() - t0, 2), "cap": data.rules.cap,
               "deep_used": sum(1 for f in finals if f.action in DEEP and f.kind == "거래처"),
               "status": dict(status), "actions": dict(actions), "full_scale_estimate": estimate,
               "random_codes": sorted(data.random_codes), "watch": watch_split(finals, data),
               "code_decided": len(by_code), "known_ties": sorted(data.known_ties), "d3_filled": filled}
    msg = (f"결정 {len(finals)}건 ({', '.join(f'{k} {v}' for k, v in actions.items())}), "
           f"코드가 바꾼 결정 {status.get('바뀜', 0)}건, 막힌 결정 {status.get('막힘', 0)}건")
    if mode_note:
        log_out["mode_note"] = mode_note
        msg += f". {mode_note}"
    if filled:
        msg += f". 남은 D3 자리를 보류된 {len(filled)}곳에 채움({', '.join(filled)})"
    if dropped_types:
        msg += f". 고객 유형에 쓰지 않는 원인 코드 {dropped_types}개를 결정에서 뺌(원인 코딩 '유형 불일치')"
    if stopped := [m for m in metas if m.get("budget_stopped")]:
        log_out["partial"] = "비용 상한으로 일부만 처리됨"
        log_out["budget_stopped_batches"] = [m["batch"] for m in stopped]
        msg += (f". [확인 필요] 비용 상한으로 일부만 처리됨: 묶음 {len(stopped)}개, "
                f"처리하지 못한 대상 {status.get('확인 필요', 0)}곳은 '확인 필요'로 남김")
    if failed := [m for m in metas if m.get("fallback")]:
        msg += f". [확인 필요] 에이전트가 실패해 규칙 기반으로 대신한 묶음 {len(failed)}개: {failed[0]['fallback'][:120]}"
        log_out["fallback_batches"] = len(failed)
    return StepResult.next(msg, orchestrator_decisions=[f.model_dump() for f in finals], orchestrator_log=log_out,
                           hypothesis_candidates=hypothesis_candidates(finals))


def interview(ctx: Context) -> StepResult:
    """인터뷰어 (M17). 오케스트레이터가 '인터뷰'(사장이 링크나 QR로 직접)나 '담당자 연락'(담당자가 방문이나 전화로 같은
    질문을 진행하며 받아 적음)을 고른 거래처마다 대화를 연다. 영업 담당자가 마감(승인)할 때까지 기다린다."""
    from axagent.decide import interview as iv
    from axagent.decide.orchestrator import INTERVIEW, VISIT_INTERVIEW
    from axagent.review.cards import interview_card

    decs = ctx.get("orchestrator_decisions") or []
    targets = [d for d in decs if d.get("kind") == "거래처" and d.get("action") in (INTERVIEW, VISIT_INTERVIEW)]
    if not targets:
        return StepResult.go("interview_finalize", "인터뷰 대상 없음 (인터뷰나 담당자 연락을 고른 거래처가 없음)",
                             interview_index=[])
    ref = load_refdata(ctx.config.get("assets_dir"))
    have = {s.account: s for s in iv.load_sessions(ctx.store, ctx.run_id) if not s.demo}
    new = [iv.new_session(ctx.run_id, d, route=iv.LINK_ROUTE if d["action"] == INTERVIEW else iv.FIELD_ROUTE)
           for d in targets if d["target"] not in have]
    sessions = list(have.values()) + new
    max_q = ref.th.int(K.INTERVIEW_MAX_Q)
    card = interview_card(sessions, step=ctx.step, approver=roles.SALES, max_q=max_q)
    direct = sum(s.route == iv.LINK_ROUTE for s in sessions)
    msg = (f"인터뷰 {len(sessions)}곳 (사장 직접 {direct}곳, 담당자 연락 {len(sessions) - direct}곳). 질문 최대 {max_q}개. "
           "영업 담당자가 마감하면 결과를 모아 처방으로 이어짐")
    r = StepResult.next(msg, interview_index=[s.sid for s in sessions])
    for s in new:
        r.artifacts[f"{iv.PREFIX}{s.sid}"] = s.model_dump()
    r.artifacts[card_key(ctx.step)] = card.model_dump()
    r.approval_summary = "인터뷰를 마감하면 결과를 모아 처방으로 이어집니다\n" + "\n".join(
        f"{s.account} · {s.route} · 가설 {', '.join(s.hypothesis.get('cause_codes') or []) or '없음'}" for s in sessions)
    return r


def interview_finalize(ctx: Context) -> StepResult:
    """인터뷰 마감 뒤 결과 반영 (M17). 원인이 확인된 곳은 인터뷰를 별도 출처로 세어 D4를 다시 보고, 다른 출처와 같은
    원인이면 처방 확정. 시연 대화는 근거에서 뺀다(D2). C16은 담당자에게 넘긴 기록을 남긴다."""
    from axagent.decide import interview as iv

    sessions = iv.load_sessions(ctx.store, ctx.run_id)
    if not sessions:
        return StepResult.next("인터뷰 결과 없음", interview_results={"results": [], "latency": iv.latency([])})
    eval_rounds = set((ctx.get("period_split") or {}).get("eval_rounds") or [])
    decs, results = iv.apply_results(ctx.get("orchestrator_decisions") or [], sessions, ctx.get("cause_codes") or [],
                                     eval_rounds)
    lat = iv.latency(sessions)
    urgent = [x for x in results if x.get("urgent")]
    n = {k: sum(x["applied"] == k for x in results) for k in ("처방 확정", "다음 설문에서 확인", "원인 없음, 다음 회차로")}
    msg = (f"인터뷰 {len(sessions)}건 마감: 처방 확정 {n['처방 확정']}곳, 다음 설문에서 확인 {n['다음 설문에서 확인']}곳, "
           f"원인 없음 {n['원인 없음, 다음 회차로']}곳, 담당자에게 넘김 {len(urgent)}곳, 시연 대화 {sum(s.demo for s in sessions)}건"
           f"(근거에서 뺌). 턴당 응답 평균 {lat['mean']}초")
    return StepResult.next(msg, orchestrator_decisions=decs,
                           interview_results={"results": results, "latency": lat, "urgent": urgent})


def _own_cases(ctx: Context) -> list[dict]:
    """33부: 기준 실행 사슬의 우리 처방 결과 사례(성공 가능성 계산에 함께 셈). 가상 사례는 시연 실행에서만."""
    from axagent.track import loop

    return loop.own_cases(ctx.store, ctx.config.get("base_run"), virtual_ok=loop.showcase(ctx.config))


def _retention(ctx: Context, ref: Any) -> Any:
    """36부: 거래 유지 가치 판정 재료. '유지 가치 계산' 스위치가 꺼져 있으면 None."""
    from axagent.decide import retention

    return retention.for_run(ctx.store, ctx.run_id, ref)


def prescribe(ctx: Context) -> StepResult:
    """처방 조합 (M9). 처방 확정된 거래처와 '바로 처방' 세그먼트에 액션을 붙인다. 승인은 승인 ②(M16)에서."""
    from datetime import date

    from axagent.decide.orchestrator import DecisionRules
    from axagent.decide.prescribe import (
        AI, NEEDS_CHECK, RANDOM, RULE, SYSTEM, Assumptions, RxBatch, apply_limits, build_targets, discount_rules,
        limits_of,
        make_prescriptions, plan_totals, random_pick, rule_pick, run_batch, type_averages,
    )
    from axagent.llm.budget import run_parallel

    ref = load_refdata(ctx.config.get("assets_dir"))
    s = Settings()
    rules = DecisionRules.from_ref(ref, 0)
    targets = build_targets(ctx.get("orchestrator_decisions") or [], ctx.get("blindspots") or [],
                            metric_drop=rules.metric_drop, consent=ctx.get("table:consent") or [],
                            customers=ctx.get("table:customers") or [], orders=ctx.get("train:orders") or [])
    stopped = set((ctx.get("loop_inputs") or {}).get("terminated") or {})
    if stopped:                                   # 33부: 계약 해지 거래처는 처방 대상에서 뺀다(분석 단계에서 이미 뺐지만 한 번 더)
        targets = [t for t in targets if t.target not in stopped]
    own = _own_cases(ctx)
    from axagent.sectors import enabled as sectors_on

    if sectors_on(ctx.config):                    # 24부: 섹터 문맥(대상 섹터·업종 액션 거르기)
        from axagent.sectors import load_book

        sbook, assign = load_book(ctx.config.get("assets_dir")), ctx.get("sector_assign") or {}
        for t in targets:
            a = assign.get(t.target)
            if a:
                t.sector = {"sector": a.get("sector"), "industry": a.get("industry")}
            elif t.kind == "세그먼트":
                t.sector = {"sector": (sbook.sectors_for_type(t.customer_type) or [""])[0], "industry": None}
    asm = Assumptions(ref, ctx.config.get("assumption_overrides"))
    asm.retention = _retention(ctx, ref)               # 36부: 스위치가 꺼져 있으면 None(예전 계산 그대로)
    limits = limits_of(asm)
    if not targets:
        return StepResult.next("처방할 대상 없음 (처방 확정 거래처와 '바로 처방' 세그먼트가 없음)", prescriptions=[],
                               rx_rule=[], rx_random=[], rx_log={"targets": 0, "limits": {AI: limits.model_dump()}})
    lib = ctx.get("case_library") or {}
    cases = lib.get("cases") or ctx.get("cases") or []
    today = date.fromisoformat(ctx.config["today"]) if ctx.config.get("today") else date.today()
    type_avg = type_averages(targets)
    use_ai = ctx.config.get("prescriber", "ai") == "ai"

    def ask(text):
        return ctx.structured(RxBatch, system=SYSTEM, user=text), {"model_calls": 1}

    size = max(1, int(ctx.config.get("prescribe_batch_size") or 8))
    batches = [targets[i:i + size] for i in range(0, len(targets), size)]
    cost0 = (ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0
    t0 = time.perf_counter()
    results = run_parallel(lambda nb: run_batch(nb[0], nb[1], ref=ref, cases=cases, asm=asm, today=today,
                                                type_avg=type_avg, ask=ask if use_ai else None, own=own),
                           list(enumerate(batches, start=1)), max_workers=getattr(ctx.llm, "max_concurrency", 4))
    for r in results:
        if isinstance(r, Exception):
            raise r
    seconds = round(time.perf_counter() - t0, 2)
    cost = round(((ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0) - cost0, 4)
    by_target = {t.target: t for t in targets}
    pos = {t.target: i for i, t in enumerate(targets)}          # 동시에 돈 묶음의 결과는 입력 순서로 다시 정렬
    ai_picks = sorted((p for r in results for p in r.picks.values()), key=lambda p: (pos.get(p.target, len(pos)), p.target))
    # 시험용(api_check m12): 검토 에이전트가 잡는지 재려고 일부러 틀린 처방을 심는다. 실제 실행에서는 쓰지 않는다
    planted = {t: a for t, a in ((ctx.config.get("test_plant") or {}).get("picks") or {}).items() if t in by_target}
    if planted:
        from axagent.decide.prescribe import Pick

        ai_picks = [p for p in ai_picks if p.target not in planted] + [
            Pick(target=t, action_ids=list(a), reason="시험용으로 심은 처방") for t, a in planted.items()]
    unfinished = [t for r in results for t in r.meta.get("unfinished") or []]
    plans = {AI: ai_picks,
             RULE: [p for t in targets if (p := rule_pick(t, ref, cases, own=own))],
             RANDOM: [p for t in targets if (p := random_pick(t, ref, run_seed(ctx)))]}
    out, used, totals = {}, {}, {}
    for plan, picks in plans.items():
        rx = make_prescriptions(plan, picks, by_target, ref, cases, asm, today, type_avg, own=own)
        share, banned = discount_rules(ref)
        used[plan] = apply_limits(rx, limits, discount_share=share, discount_only_banned=banned).model_dump()
        totals[plan] = plan_totals(rx)
        out[plan] = [p.model_dump() for p in rx]
    if sectors_on(ctx.config):                    # 24부: 업종 성수기로 실행 권장 시기(업종 표본이 충분할 때만)
        from axagent.sectors import SK
        from axagent.sectors import season as sea

        sidx = ctx.get("sector_index") or {}
        cal = sea.load_calendar(ctx.config.get("assets_dir"))
        min_m = int(SK.get(ref.th, SK.TIMING_MONTHS))
        for p in out[AI]:
            ind = ((ctx.get("sector_assign") or {}).get(p.get("target")) or {}).get("industry")
            if ind and ind in (sidx.get("industries") or {}):    # 25부 C: 2년 이상이면 데이터, 아니면 섹터, 아니면 달력 가정
                lv = sea.levels_for(ind, sidx, cal, min_months=min_m)
                tm = sea.timing_from_levels(lv["levels"], today.isoformat()[:7], industry=ind, basis=lv["basis"],
                                            years=lv["years"])
                if tm:
                    p["timing"] = tm
    metas = [r.meta for r in results]
    log = {"targets": len(targets), "dropped": sum(t.dropped for t in targets), "mode": "AI" if use_ai else "규칙",
           "batches": metas, "model_calls": sum(m["model_calls"] for m in metas), "cost": cost, "seconds": seconds,
           "limits": used, "limit_basis": limits.basis, "demo_assumptions": limits.demo, "totals": totals,
           "needs_check": unfinished, "no_candidates": [t for m in metas for t in m.get("no_candidates") or []],
           "today": today.isoformat(), "planted_picks": planted}
    if own:
        log["own_cases"] = {"n": len(own), "virtual": sum(1 for c in own if c.get("virtual")),
                            "ids": [c["id"] for c in own][:20]}
    t = totals[AI]
    lim = used[AI]
    msg = (f"처방 {t['selected']}건 선택, 한도 초과 보류 {t['held']}건 (대상 {len(targets)}곳, 매출 회복 대상 "
           f"{log['dropped']}곳). 영업 방문 {lim['visits_used']}/{lim['visits_cap']}회, 발송 {lim['sends_used']:,}/"
           f"{lim['sends_cap']:,}건. 규칙 기반 비교 {totals[RULE]['selected']}건, 무작위 비교 {totals[RANDOM]['selected']}건")
    if unfinished:
        log["partial"] = "비용 상한으로 일부만 처리됨"
        msg += f". [{NEEDS_CHECK}] 비용 상한으로 AI 고르기를 못 끝낸 대상 {len(unfinished)}곳: {', '.join(unfinished)}"
    if limits.demo:
        msg += f". 시연용 가정: {'; '.join(limits.demo)}"
    return StepResult.next(msg, prescriptions=out[AI], rx_rule=out[RULE], rx_random=out[RANDOM], rx_log=log,
                           rx_targets=[t.model_dump(exclude={"sector"} if t.sector is None else None) for t in targets])


def card(ctx: Context) -> StepResult:
    """처방 카드 (M10). 우선순위 목록 두 개, 목록마다 공식 하나, 카드 글과 문체 검사."""
    from axagent.decide.card import CardBatch, build_cards, system_prompt, write_cards
    from axagent.decide.prescribe import Target
    from axagent.llm.budget import BudgetExceeded, run_parallel

    ref = load_refdata(ctx.config.get("assets_dir"))
    targets = [Target.model_validate(t) for t in ctx.get("rx_targets") or []]
    rx = ctx.get("prescriptions") or []
    if not targets or not rx:
        return StepResult.next("처방 카드 없음 (처방 조합 결과가 없음)", rx_cards=[], card_log={"cards": 0})
    segs = {x["segment"]: x for x in (ctx.get("summary_list") or {}).get("segments") or []}
    cards = build_cards(rx, targets, ref, segment_info=segs)
    by_t = {t.target: t for t in targets}
    # 가설 문항(사실·정도)의 답을 그 원인 카드의 근거 숫자로 (선택지 코드표가 함께 올라온 다음 회차)
    bank = ChoiceBank(ctx.get("table:question_bank") or [])
    if bank.facts:
        resp = ctx.get("train:responses_clean") or ctx.get("train:responses") or []
        seg_members: dict[str, set[str]] = defaultdict(set)
        for r in resp:
            seg_members[str(r.get("customer_type"))].add(str(r.get("customer_code")))
        for c in cards:
            who = {c.target} if c.kind == "거래처" else seg_members.get(c.target) or set()
            c.facts = bank.fact_lines(resp, c.cause_codes, who)
    system = system_prompt(ref, (ctx.get("case_library") or {}).get("style_candidates") or [])
    use_ai = ctx.config.get("card_writer", "ai") == "ai"

    def ask(text):
        return ctx.structured(CardBatch, system=system, user=text)

    size = max(1, int(ctx.config.get("card_batch_size") or 6))
    batches = [cards[i:i + size] for i in range(0, len(cards), size)]
    cost0 = (ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0
    t0 = time.perf_counter()
    results = run_parallel(lambda b: write_cards(b, by_t, ref=ref, ask=ask if use_ai else None), batches,
                           max_workers=getattr(ctx.llm, "max_concurrency", 4))
    stopped = [r for r in results if isinstance(r, BudgetExceeded)]
    for r in results:
        if isinstance(r, Exception) and not isinstance(r, BudgetExceeded):
            raise r
    metas = [r for r in results if isinstance(r, dict)]
    # 시험용(api_check m12): 정규식이 못 잡는 대구와 비유를 카드 글에 심는다
    planted = (ctx.config.get("test_plant") or {}).get("text") or {}
    for c in cards:
        for k, v in (planted.get(c.target) or {}).items():
            setattr(c, k, v)
    log = {"cards": len(cards), "formulas": {c.list_key: c.formula for c in cards}, "planted_text": planted,
           "model_calls": sum(m["model_calls"] for m in metas), "seconds": round(time.perf_counter() - t0, 2),
           "cost": round(((ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0) - cost0, 4),
           "rewritten": [t for m in metas for t in m["rewritten"]],
           "style_hits_first": sum(m["style_hits_first"] for m in metas),
           "style_hits_final": sum(m["style_hits_final"] for m in metas),
           "needs_check": [t for m in metas for t in m["needs_check"]],
           "fallback_batches": sum(1 for m in metas if m.get("fallback")),
           "fallbacks": [m["fallback"] for m in metas if m.get("fallback")]}
    msg = (f"처방 카드 {len(cards)}장 ("
           + ", ".join(f"{k} {sum(c.list_key == k for c in cards)}장 {f}" for k, f in log["formulas"].items())
           + f"). 문체 다시 쓰기 {len(log['rewritten'])}장, 문체 확인 필요 {len(log['needs_check'])}장")
    if log["fallback_batches"]:
        msg += (f". [확인 필요] 규칙 대체로 낸 결과: 모델 호출이 실패해 카드 글 없이 코드가 쓴 숫자와 근거만 남긴 묶음 "
                f"{log['fallback_batches']}개")
    if stopped:
        log["partial"] = "비용 상한으로 일부만 처리됨"
        msg += f". [확인 필요] 비용 상한으로 글을 쓰지 못한 묶음 {len(stopped)}개"
        for c in cards:
            if not c.style:
                c.style = {"status": "확인 필요 (비용 상한으로 글을 쓰지 못함)"}
    cards.sort(key=lambda c: (c.list_key, c.rank))
    return StepResult.next(msg, rx_cards=[c.model_dump() | {"text": c.text()} for c in cards], card_log=log)


def review(ctx: Context) -> StepResult:
    """검토 에이전트 (M12). 카드 글까지 보고 반려하면 M9(다시 고르기)나 M10(다시 쓰기)으로 한 번 되돌린다."""
    from datetime import date

    from axagent.decide.card import Card, CardBatch, build_cards, system_prompt as card_system, write_cards
    from axagent.decide.prescribe import (
        AI, OVER_LIMIT, SELECTED, SYSTEM as RX_SYSTEM, Assumptions, Prescription, RxBatch, Target, apply_limits,
        discount_rules, limits_of, make_prescriptions, plan_totals, run_batch, type_averages,
    )
    from axagent.decide.review import ACTION_MISMATCH, SYSTEM, Issue, ReviewBatch, issue_note, run_review
    from axagent.llm.budget import run_parallel

    ref = load_refdata(ctx.config.get("assets_dir"))
    rows = ctx.get("rx_cards") or []
    if not rows:
        return StepResult.next("검토할 처방 카드 없음", review_log={"cards": 0})
    targets = {t.target: t for t in (Target.model_validate(x) for x in ctx.get("rx_targets") or [])}
    cards = [Card.model_validate(c) for c in rows]
    if ctx.config.get("review_agent", "on") == "off":
        return StepResult.next("검토 에이전트를 끈 실행", review_log={"cards": len(cards), "off": True})
    lib = ctx.get("case_library") or {}
    cases = lib.get("cases") or ctx.get("cases") or []
    asm = Assumptions(ref, ctx.config.get("assumption_overrides"))
    asm.retention = _retention(ctx, ref)               # 36부: 스위치가 꺼져 있으면 None(예전 계산 그대로)
    limits = limits_of(asm)
    share, banned = discount_rules(ref)
    rx_log = dict(ctx.get("rx_log") or {})
    today = date.fromisoformat(rx_log.get("today") or date.today().isoformat())
    type_avg = type_averages(list(targets.values()))
    segs = {x["segment"]: x for x in (ctx.get("summary_list") or {}).get("segments") or []}
    card_sys = card_system(ref, lib.get("style_candidates") or [])
    rx_before = ctx.get("prescriptions") or []
    state = {"cards": {c.target: c for c in cards}, "rx": [Prescription.model_validate(p) for p in rx_before],
             "repicked": []}
    limit_notes = ("처방용 영업 방문 한도", "월 개인 발송 한도", "함께 쓸 할인 아닌", "한 고객 처방 안의 할인")

    # 판정 단계라 캐시를 쓰지 않고, 검토 모델(gpt-5)이 오류나 시간 초과로 실패하면 기본 모델로 한 번 넘어간다
    ask, fallbacks, primary, fallback_model = _review_asker(ctx, SYSTEM, ReviewBatch)

    def ask_rx(text):                   # M9 다시 고르기는 처방 조합 단계의 모델과 설정으로
        return ctx.structured(RxBatch, system=RX_SYSTEM, user=text, task="prescribe"), {"model_calls": 1}

    def ask_card(text):                 # M10 다시 쓰기는 처방 카드 단계의 모델과 설정으로
        return ctx.structured(CardBatch, system=card_sys, user=text, task="card")

    def revise(rejected: dict[str, list[dict]]) -> list[Card]:
        notes = {t: issue_note([Issue.model_validate(i) for i in iss]) for t, iss in rejected.items()}
        act = {t: {i["action_id"] for i in iss if i["kind"] == ACTION_MISMATCH} for t, iss in rejected.items()}
        act = {t: a for t, a in act.items() if a}
        if act:                          # M9로 되돌림: 그 대상만 반려된 액션을 빼고 다시 고른다
            own = _own_cases(ctx)
            res = run_batch(0, [targets[t] for t in act], ref=ref, cases=cases, asm=asm, today=today,
                            type_avg=type_avg, ask=ask_rx, exclude=act, feedback={t: notes[t] for t in act}, own=own)
            new = make_prescriptions(AI, list(res.picks.values()), targets, ref, cases, asm, today, type_avg, own=own)
            rx = [p for p in state["rx"] if p.target not in act or
                  (p.target not in res.picks and p.action_id not in act[p.target])] + new
            for p in rx:                 # 한도는 처음부터 다시 맞춘다
                if p.status == OVER_LIMIT:
                    p.status = SELECTED
                p.notes = [n for n in p.notes if not n.startswith(limit_notes)]
            apply_limits(rx, limits, discount_share=share, discount_only_banned=banned)
            state["rx"] = rx
            state["repicked"] += list(act)
            fresh = {c.target: c for c in build_cards([p.model_dump() for p in rx], list(targets.values()), ref,
                                                      segment_info=segs)}
            for t, c in fresh.items():
                old = state["cards"].get(t)
                if old is not None and t not in act:
                    c.situation, c.reason, c.style, c.checks = old.situation, old.reason, old.style, old.checks
                    lines = {a.action_id: a.line for a in old.actions}
                    for a in c.actions:
                        a.line = lines.get(a.action_id, "")
            state["cards"] = fresh
        todo = [state["cards"][t] for t in rejected if t in state["cards"]]
        write_cards(todo, targets, ref=ref, ask=ask_card, feedback=notes)   # M10으로 되돌림: 카드 글을 다시 쓴다
        return todo

    t0 = time.perf_counter()
    cost0 = (ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0
    reviewed, rlog = run_review(cards, targets, ref, ask=ask, revise=revise, max_revisions=ref.th.int(K.MAX_REVISIONS),
                                map_fn=lambda f, xs: run_parallel(f, xs, max_workers=getattr(ctx.llm, "max_concurrency", 4)))
    fell = {t for f in fallbacks for t in f["targets"]}
    final = []
    for c in reviewed:                   # 다시 고른 뒤 순위와 한도가 바뀐 카드는 새 카드에 검토 결과를 옮긴다
        base = state["cards"].get(c.target, c)
        base.review, base.checks = c.review, c.checks
        base.review["reviewer"] = fallback_model if c.target in fell else (primary or "")
        if c.target in fell:
            base.review["fallback"] = f"{primary}가 실패해 {fallback_model}로 검토함"
        final.append(base)
    final.sort(key=lambda c: (c.list_key, c.rank))
    rlog.update(cards=len(final), seconds=round(time.perf_counter() - t0, 2), repicked=state["repicked"],
                reviewer=primary, fallback_model=fallback_model, fallbacks=fallbacks,
                cost=round(((ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0) - cost0, 4),
                dropped=sum(len(h.get("dropped") or []) for c in final for h in c.review.get("rounds") or []))
    st = rlog["status"]
    msg = (f"검토 {len(final)}장: 통과 {st['통과']}장, 반려 후 수정해 통과 {st['반려 후 수정해 통과']}장, "
           f"확인 필요 {st['확인 필요']}장")
    if state["repicked"]:
        msg += f". 다시 고른 대상 {', '.join(state['repicked'])}"
    if fallbacks:
        msg += f". [확인 필요] 검토 모델 {primary}가 실패해 {fallback_model}로 검토한 묶음 {len(fallbacks)}개"
    if rlog.get("not_reviewed"):
        msg += f". [확인 필요] 검토 안 됨 {len(rlog['not_reviewed'])}장"
    out = {"rx_cards": [c.model_dump() | {"text": c.text()} for c in final], "review_log": rlog,
           "rx_cards_before_review": rows}
    if state["repicked"]:
        rx_log.setdefault("limits", {})[AI] = limits.model_dump() | {
            "visits_used": sum(p.numbers.visits for p in state["rx"] if p.status == SELECTED),
            "sends_used": sum(p.numbers.sends for p in state["rx"] if p.status == SELECTED)}
        rx_log.setdefault("totals", {})[AI] = plan_totals(state["rx"])
        timing_of = {(x.get("target"), x.get("action_id")): x["timing"] for x in rx_before if x.get("timing")}
        out.update(prescriptions=[_with_timing(p.model_dump(), timing_of) for p in state["rx"]], prescriptions_before_review=rx_before,
                   rx_log=rx_log)
    return StepResult.next(msg, **out)


def _asker_with_fallback(ctx: Context, system: str, schema: Any, task: str, *, use_cache: bool | None = None
                         ) -> tuple[Callable[[str], Any], list[dict], str | None, str]:
    """단계별 모델 설정의 모델(OpenAI면 검토와 설문 쓰기는 gpt-5)로 부르는 함수. 오류나 시간 초과로 실패하면 기본 모델로
    한 번 넘어가고 기록한다. 비용 상한은 넘어가지 않고 그대로 올린다."""
    import re

    from axagent.llm import LLMError
    from axagent.llm.budget import BudgetExceeded

    primary = ctx.llm.resolve(task)[0] if hasattr(ctx.llm, "resolve") else None
    fallback_model = ctx.config.get(f"{task}_fallback_model") or ctx.config.get("review_fallback_model") \
        or getattr(getattr(ctx.llm, "provider", None), "model", None) or Settings().resolved_model
    # 공급자 기본 모델(18부: 응답 캐시 재생에서 .env가 fake여도 캐시를 채운 공급자의 기본 모델로 넘어가게)
    fallbacks: list[dict] = []
    kw = {} if use_cache is None else {"use_cache": use_cache}

    def ask(text):
        try:
            return ctx.structured(schema, system=system, user=text, task=task, **kw)
        except BudgetExceeded:
            raise
        except LLMError as e:
            if not primary or primary == fallback_model:
                raise
            fallbacks.append({"targets": re.findall(r"^(?:대상|문항|재료) (.+?) \(", text, re.M), "from": primary,
                              "to": fallback_model, "error": str(e)[:200]})
            return ctx.structured(schema, system=system, user=text, task=task, model=fallback_model, **kw)

    return ask, fallbacks, primary, fallback_model


def _review_asker(ctx: Context, system: str, schema: Any) -> tuple[Callable[[str], Any], list[dict], str | None, str]:
    """검토 모델로 부르는 함수. 판정이라 캐시를 쓰지 않는다. 처방 카드 검토(M12)와 설문 자동 검수(M14)가 같이 쓴다."""
    return _asker_with_fallback(ctx, system, schema, "review", use_cache=False)


def questionnaire(ctx: Context) -> StepResult:
    """다음 회차 설문 생성 (M14). 승인 ①은 영업 팀장. 반려하면 의견을 붙여 새 문항을 다시 쓴다."""
    from axagent.decide import questionnaire as qn
    from axagent.decide.review import ReviewBatch
    from axagent.ingest.responses import question_types
    from axagent.llm.budget import BudgetExceeded

    ref = load_refdata(ctx.config.get("assets_dir"))
    book = ResponseBook.load(ctx.get)
    eval_rounds = set((ctx.get("period_split") or {}).get("eval_rounds") or [])
    train_rounds = [r for r in book.order if r not in eval_rounds]
    rows = {r: book.rounds[r].rows + book.rounds[r].flagged_rows for r in book.order}
    qtypes = question_types([x for r in train_rounds for x in rows[r]])
    customers = {str(c["customer_code"]): c.get("customer_type") for c in ctx.get("table:customers") or []}
    for r in book.order:                           # 고객 정보에 없는 응답자도 응답의 고객 유형으로
        for x in rows[r]:
            customers.setdefault(str(x.get("customer_code")), x.get("customer_type"))
    consent = {str(c["customer_code"]) for c in ctx.get("table:consent") or [] if c.get("consent") is True}
    lib = ctx.get("case_library") or {}
    company = [q for q in lib.get("questions") or [] if q.get("text")]
    evidence_text = {e["id"]: e.get("text", "") for f in ctx.get("orchestrator_decisions") or []
                     for e in f.get("evidence") or []}
    feedback = ctx.feedback()

    core = qn.core_questions(rows, train_rounds, qtypes, ref)
    cands = ctx.get("hypothesis_candidates") or []
    hyp_source = "M8 D1 가설"
    if (li := ctx.get("loop_inputs")) and li.get("questions"):     # 33부: 갱신 에이전트의 '다음 설문 문항 후보'
        from axagent.track import loop

        cands = loop.merge_hypotheses(cands, li, ref.th.int(K.HYPOTHESES_MAX))
        hyp_source = "M8 D1 가설과 갱신 에이전트 문항 후보"
    hyps = qn.hypotheses_from_m8(cands, ref, customers=customers, evidence_text=evidence_text)
    if not hyps:                                    # M8 가설이 없을 때만 LLM이 고른다
        hyp_source = "M8 가설이 없어 반복된 원인에서 LLM이 고름"
        pool = qn.repeated_causes(ctx.get("cause_codes") or [], ref, covered=set(), per_survey=8)
        lo, hi = ref.th.int(K.HYPOTHESES_MIN), ref.th.int(K.HYPOTHESES_MAX)
        hyps = qn.choose_hypotheses(pool, ref, lambda text: ctx.structured(
            qn.HypPickBatch, system=f"{qn.HYP_SYSTEM} 하한 {lo}개, 상한 {hi}개.", user=text))
    # 반복된 원인은 따로 문항을 쓰지 않고 원인 문항 선택지의 빈도 순서로 쓴다 (11/20 둘째)
    freq = qn.cause_frequency(ctx.get("cause_codes") or [], train_rounds)
    types_present = {t for t in customers.values() if t in (qn.PERSONAL, *qn.ACCOUNT_TYPES)} or None
    dormant = qn.dormant_customers(ctx.get("train:orders") or [], customers, ref)
    seg_targets = [f["target"] for f in ctx.get("orchestrator_decisions") or []
                   if f.get("kind") == "세그먼트" and f.get("action") == "다음 설문에서 확인"]

    short: list[qn.Question] = []
    if dormant:
        short += qn.template_questions(ref, "휴면 확인", qn.DORMANT_SURVEY)
    if seg_targets or any(m.survey == qn.SEGMENT_SURVEY for m in hyps):
        short += qn.template_questions(ref, "세그먼트 확인", qn.SEGMENT_SURVEY)
    company_texts = [qn.strip_number(q["text"]) for q in company]
    base = short + [qn.storage_question(ref)] + qn.cause_questions(hyps, freq, ref, types_present)
    existing = {sv: [q.text for q in base if q.survey == sv] + company_texts
                for sv in (qn.B2B_SURVEY, qn.B2C_SURVEY, qn.DORMANT_SURVEY, qn.SEGMENT_SURVEY)}
    system = qn.system_prompt(ref, company)

    # 설문 문항은 고객이 읽는 글이라 쓰는 모델도 gpt-5(단계별 모델 설정). 실패하면 기본 모델로 한 번 넘어가고 기록
    draft_ask, draft_fallbacks, writer, writer_fallback = _asker_with_fallback(ctx, system, qn.QDraftBatch, "questionnaire")

    def ask(text):
        note = f"담당자 반려 의견: {feedback}\n\n" if feedback else ""
        return draft_ask(note + text)

    t0 = time.perf_counter()
    # 설문 구성: 회사 핵심 문항 → 원인 문항(코드, LLM 안 부름) → 가설 확인 문항 0~2개(LLM) → DS03 → 자유 의견
    questions, new, comp = qn.compose_surveys(core=core, hyps=hyps, freq=freq, ref=ref, ask=ask, existing=existing,
                                              types_present=types_present, extra_fixed=short)
    dlog, plan = comp["draft"], comp["hypothesis_plan"]
    materials = hyps

    review_ask, fallbacks, reviewer, fallback_model = _review_asker(ctx, qn.REVIEW_SYSTEM, ReviewBatch)
    if new:
        reviewed, rlog = qn.review_questions(new, materials, ref=ref, review_ask=review_ask, draft_ask=ask,
                                             existing=existing, max_revisions=ref.th.int(K.MAX_REVISIONS))
    else:
        rlog = {"status": {"통과": 0, "반려 후 수정해 통과": 0, "확인 필요": 0, "검토 안 됨": 0}, "not_reviewed": []}
    from axagent.cases import knowhow as khm

    kh_found, kh_qs, kh_rec = None, [], {}
    if khm.is_on(ref.th):                          # 36부: 스스로 회복 거래처에만 가는 회복 방법 문항 2개(정해진 문구)
        kh_found = khm.find(ctx.store, ctx.run_id, ref)
        kh_qs, kh_rec = khm.questions(kh_found, ref, ctx.config.get("assets_dir"))
        questions = list(questions) + kh_qs
    time_notes = comp["layout_notes"] + qn.fit_time(questions, ref)
    missing = qn.coverage(hyps, questions, plan)
    surveys = {q.survey for q in questions}
    rec = qn.recipients(customers=customers, consent=consent, dormant=dormant, segment_targets=seg_targets,
                        surveys=surveys)
    if kh_rec:
        rec[qn.KNOWHOW_SURVEY] = kh_rec
    rlog.update(reviewer=reviewer, fallback_model=fallback_model, fallbacks=fallbacks)
    dlog.update(writer=writer, fallback_model=writer_fallback, fallbacks=draft_fallbacks)
    card = questionnaire_card(questions, materials, step=ctx.step, approver=roles.LEAD, hyp_source=hyp_source,
                              missing_hyp=missing, time_notes=time_notes, recipients=rec, review_log=rlog,
                              draft_log=dlog, seconds_cap={sv: qn.time_cap(sv, ref) for sv in dict.fromkeys(q.survey for q in questions)},
                              hypothesis_plan=plan)
    log = {"materials": [m.model_dump() for m in materials], "hypothesis_source": hyp_source, "draft": dlog,
           "review": rlog, "time_notes": time_notes, "missing_hypotheses": missing, "recipients": rec,
           "seconds": round(time.perf_counter() - t0, 2), "dormant": dormant, "hypothesis_plan": plan,
           "cause_frequency": freq}
    inc = [q for q in questions if q.status == qn.INCLUDED]
    by_status = Counter(r["status"] for r in plan)
    msg = (f"설문 {len(surveys)}종, 문항 {len(inc)}개(새 문항 {sum(not q.fixed for q in inc)}개, 바꾸지 않는 문항 "
           f"{sum(q.fixed for q in inc)}개). 가설 {len(hyps)}개({hyp_source}): 원인 문항으로 확인 "
           f"{by_status[qn.BY_CAUSE_Q]}, 가설 확인 문항 {by_status[qn.BY_QUESTION]}, 설문으로 묻지 않음 "
           f"{by_status[qn.BY_INTERVIEW]}, 상한으로 뺌 {by_status[qn.BY_CAP]}. 다시 쓴 문항 "
           f"{len(dlog['rewritten'])}개, 검수 반려 후 수정 {rlog['status']['반려 후 수정해 통과']}개, 확인 필요 "
           f"{rlog['status']['확인 필요'] + len(dlog['needs_check'])}개")
    if missing:
        msg += f". [확인 필요] 문항이 없는 가설 {', '.join(missing)}"
    if draft_fallbacks:
        msg += f". [확인 필요] 쓰는 모델 {writer}가 실패해 {writer_fallback}로 쓴 호출 {len(draft_fallbacks)}번"
    if kh_qs:
        khm.add_to_card(card, kh_qs, kh_rec, ref)
        msg += f". 고객 노하우: 스스로 회복 {kh_rec['count']}곳에 회복 방법 문항 {len(kh_qs)}개"
    r = StepResult.next(msg, questionnaire=[q.model_dump() for q in questions], questionnaire_log=log)
    if kh_found is not None:
        r.artifacts["knowhow_found"] = kh_found
    r.artifacts[card_key(ctx.step)] = card.model_dump()
    r.approval_summary = "다음 회차 설문 배포를 승인해 주세요\n" + "\n".join(
        f"[{q.survey}] {q.qid} {q.text} ({q.qtype}{'; ' + '/'.join(q.options) if q.options else ''})"
        for q in inc)
    return r


def evaluate(ctx: Context) -> StepResult:
    """평가 (M15). D5: 회차가 2개 이상이면 마지막 회차로, 하나뿐이면 떼어 둔 결과 사례로. AI 추천을 규칙 기반, 무작위와 비교.
    평가 기간 자료는 이 단계만 읽고, 평가 전용으로 뽑은 사례(eval_cases)와 평가 회차 원인 코드(eval_cause_codes)는
    사례집과 따로 저장한다. 앞 단계는 읽지 못한다(Context.get이 막음)."""
    from collections import Counter
    from datetime import date as _date

    from axagent.analysis.blindspot import ACCOUNT_TYPES as ATYPES
    from axagent.coding.cause import applies_to
    from axagent.decide import evaluate as ev
    from axagent.decide.orchestrator import CONFIRM, DEEP, INTERVIEW, VISIT_INTERVIEW, WATCH
    from axagent.decide.prescribe import (
        AI, SYSTEM as RX_SYSTEM, Assumptions, RxBatch, SuccessRule, Target, candidates, case_stats, fill,
        rule_ranking, run_batch, type_averages, _fits_type,
    )
    from axagent.ingest.responses import question_types
    from axagent.knowledge.extract import (
        EVAL_OUT, ExtractChunk, assign_period, doc_date, extract, period_of_text, split_chunks,
        system_prompt as kx_system,
    )

    ref = load_refdata(ctx.config.get("assets_dir"))
    s = Settings()
    split = ctx.get("period_split") or {}
    eval_rounds = list(split.get("eval_rounds") or [])
    eval_start = _date.fromisoformat(split["eval_start"]) if split.get("eval_start") else None
    method = split.get("evaluation_method") or ("마지막 회차" if eval_rounds else "사례 분리")
    book = ResponseBook.load(ctx.get)
    train_rounds = [r for r in book.order if r not in eval_rounds]
    rows = {r: book.rounds[r].rows + book.rounds[r].flagged_rows for r in book.order}
    blind = ctx.get("blindspots") or []
    cands = ctx.get("deep_candidates") or {}
    decisions = ctx.get("orchestrator_decisions") or []
    dec = {f["target"]: f for f in decisions if f.get("kind") == "거래처"}
    types = {r["code"]: r.get("customer_type") for r in blind}
    masker = ctx.masker()
    notes = []

    # 1. 정답: 평가 회차 무응답과 평가 기간 매출 지표 변화
    responded_eval = {str(x.get("customer_code")) for r in eval_rounds for x in rows.get(r, [])}
    links = {str(r["device_id"]): str(r["customer_code"]) for r in ctx.get("table:device_links") or []
             if r.get("device_id") and r.get("customer_code")}

    def dev_rows(rs):
        return [{**d, "customer_code": d.get("customer_code") or links.get(str(d.get("device_id")))} for d in rs]

    prof = {p["customer_type"]: p for p in ctx.get("data_profiles") or []}
    changes: dict[str, float] = {}
    for t in ATYPES:
        codes = [c for c, x in types.items() if x == t]
        table = (prof.get(t) or {}).get("metric_table")
        if table == "devices":
            tr = ev.monthly(dev_rows(ctx.get("train:devices") or []), "period", ("prints",))
            evs = ev.monthly(dev_rows(ctx.get("eval:devices") or []), "period", ("prints",))
        elif table == "orders":
            tr = ev.monthly(ctx.get("train:orders") or [], "order_date", ("quantity", "amount"))
            evs = ev.monthly(ctx.get("eval:orders") or [], "order_date", ("quantity", "amount"))
        else:
            continue
        changes.update(ev.eval_changes(tr, evs, codes, (prof.get(t) or {}).get("seasonal_method")))
    diag = (ctx.get("summary_list") or {}).get("diagnosis_round")
    qtypes = question_types([x for r in train_rounds for x in rows[r]])
    sat = ev.satisfaction(rows.get(str(diag), []) if diag else [], qtypes)
    top = set(cands.get("top") or [])
    rnd = set(cands.get("random") or [])
    accounts = [ev.Account(
        code=r["code"], customer_type=r.get("customer_type") or "", rank=i, train_change=r.get("metric_change"),
        satisfaction=sat.get(r["code"]), random_pick=r["code"] in rnd,
        orchestrator_pick=(dec.get(r["code"]) or {}).get("action") in DEEP,
        # 에이전트 판단: 후보 중 오케스트레이터가 관찰 유지가 아닌 결정을 낸 곳(D3 몫으로 보류된 조사도 그 판단으로 셈)
        agent_pick=r["code"] in top | rnd and ((dec.get(r["code"]) or {}).get("proposed_action")
                                              or (dec.get(r["code"]) or {}).get("action")) not in (None, WATCH),
        watch=(dec.get(r["code"]) or {}).get("action") == WATCH, candidate=r["code"] in top | rnd,
        interview=(dec.get(r["code"]) or {}).get("action") in (INTERVIEW, VISIT_INTERVIEW),
        eval_no_response=bool(eval_rounds) and r["code"] not in responded_eval, eval_change=changes.get(r["code"]))
        for i, r in enumerate(blind)]

    # 2. 평가 전용 사례: 평가 기간 회사 문서에서 뽑고(사례집과 따로), 회차가 하나면 떼어 둔 20% 사례
    eval_cases: list[dict] = []
    docs = _documents(ctx)
    if docs and eval_start:
        ddates = {f: doc_date(t, f) for f, t in docs.items()}
        chunks = []
        for i, (f, text) in enumerate(sorted(docs.items()), start=1):
            for c in split_chunks(f, text, i, period_of=lambda body, f=f: period_of_text(body, ddates[f], eval_start)):
                c.masked = masker.mask_text(c.text)
                chunks.append(c)
        assign_period(chunks, ddates, eval_start)
        only = [c for c in chunks if c.period == EVAL_OUT]
        for c in only:
            c.period = "평가 전용"
        if only:
            res = extract(only, call=lambda system, user: ctx.structured(ExtractChunk, system=system, user=user),
                          system=kx_system(ref.cause_codes, ref.actions), codebook={c.code_id for c in ref.cause_codes},
                          action_ids={a.action_id for a in ref.actions}, eval_start=None)
            known_codes = set(types)
            by_chunk = {c.id: c for c in only}
            for it in res.items:
                if it.kind == "사례" and it.data.get("result") in ("성공", "실패"):
                    src = it.source or {}
                    ch = by_chunk.get(src.get("chunk"))
                    acct = ev.account_of(it.data.get("summary") or "", it.quote or "", ch.masked if ch else "",
                                         src.get("heading") or "", known_codes)
                    eval_cases.append({"source": "평가 기간 문서", "summary": it.data.get("summary"), "quote": it.quote,
                                       "account": acct,
                                       "customer_type": it.data.get("customer_type"), "cause_codes": it.data["cause_codes"],
                                       "action_ids": it.data["action_ids"], "result": it.data["result"], "date": it.date})
    lib = ctx.get("case_library") or {}
    if method == "사례 분리" or not eval_rounds:
        eval_cases += [{"source": "떼어 둔 사례", **{k: c.get(k) for k in ("summary", "customer_type", "cause_codes",
                                                                          "action_ids", "result", "date")}}
                       for c in lib.get("holdout") or []]
    if ctx.config.get("eval_ignore_accounts"):       # 시험 설정: 회사 문서가 거래처 없이 사례를 적은 경우를 흉내
        for c in eval_cases:
            c["account"] = None
        notes.append("시험 설정: 평가 사례의 거래처를 쓰지 않음(모든 사례를 가상 대상으로 잼)")
    cases = [ev.EvalCase(cause_code=cc, customer_type=c.get("customer_type") or types.get(c.get("account") or "") or "",
                         action_id=a, result=c["result"], account=c.get("account"))
             for c in eval_cases if c.get("customer_type") or types.get(c.get("account") or "")
             for cc in c.get("cause_codes") or [] for a in c.get("action_ids") or []]
    if eval_cases and not cases:
        notes.append("평가 기간 사례에 고객 유형이나 원인 코드, 액션이 없어 처방 적중에 쓰지 못함")

    # 3. 처방 적중: (원인, 고객 유형)마다 AI와 규칙 기반 추천 순서
    lib_cases = lib.get("cases") or []
    asm = Assumptions(ref, ctx.config.get("assumption_overrides"))
    today = _date.fromisoformat((ctx.get("rx_log") or {}).get("today") or _date.today().isoformat())
    rankings: dict[str, dict[str, list[str]]] = {AI: {}, "규칙 기반": {}}
    pools, random_pools = {}, {}
    rule = SuccessRule.from_ref(ref)
    rx_targets = {t["target"]: Target.model_validate(t) for t in ctx.get("rx_targets") or []}
    ai_rx: dict[str, list[str]] = {}
    for p_ in ctx.get("prescriptions") or []:
        ai_rx.setdefault(p_["target"], []).append(p_["action_id"])

    def code_order(t, picked):
        cl, _ = candidates(t, ref, lib_cases)
        rest = [a for a in cl if a.action_id not in picked]
        rest.sort(key=lambda a: -((lambda n, st: (n.effect_mid or 0) * rule.p(st) / n.cost if n.cost else float("inf"))(
            fill(t, a, asm, today), case_stats(lib_cases, t.cause_codes, a.action_id))))
        return cl, [a.action_id for a in rest]

    # 거래처가 적힌 사례는 AI가 그 거래처에 실제로 낸 처방(근거를 본 고르기)으로 잰다
    for c in cases:
        t = rx_targets.get(c.account or "")
        if c.result != "성공" or t is None or c.account not in ai_rx or c.cause_code not in t.cause_codes:
            continue
        key = ev.case_key(c)
        cl, rest = code_order(t, ai_rx[c.account])
        rankings[AI][key] = (ai_rx[c.account] + rest)[:3]
        rankings["규칙 기반"][key] = [a.action_id for a in rule_ranking(t, ref, lib_cases)][:3]
        pools[key] = len(cl)
        random_pools[key] = [a.action_id for a in ref.actions if _fits_type(a, t)]
    # 그 밖의 사례는 (원인, 유형)마다 M9 고르기를 새로 돌린다
    keys = sorted({(c.cause_code, c.customer_type) for c in cases if c.result == "성공" and ev.case_key(c) not in pools})
    # 가상 대상에는 학습 기간에서 같은 고객 유형, 같은 원인 코드가 붙은 응답 3~5개를 근거로 준다(평가 기간 자료는 안 씀)
    train_codes = ctx.get("cause_codes") or []
    synth = {}
    for k in keys:
        evid = [e | {"text": masker.mask_text(e["text"])} for e in ev.synth_evidence(train_codes, k[0], k[1], eval_rounds)]
        # 이름 앞에 '평가'를 붙이면 실제 모델이 '대상 평가 C07 …' 머리줄에서 '평가'를 꼬리표로 보고 빼고 답해(E·F·G 고정본 재생성)
        # 이름 검사에 걸려 기본 템플릿으로 대신했다. 이름은 원인과 유형만 둔다(11/22 16부 결정 4)
        synth[k] = Target(target=f"{k[0]} {k[1]}", kind="세그먼트" if k[1] == "개인 고객" else "거래처",
                          customer_type=k[1], decision="처방 확정", cause_codes=[k[0]], evidence=evid,
                          evidence_ids=[e["id"] for e in evid], sources=["설문 응답"] if evid else [])
    synth_meta: dict = {}
    if synth:
        r = run_batch(0, list(synth.values()), ref=ref, cases=lib_cases, asm=asm, today=today, type_avg={},
                      ask=lambda text: (ctx.structured(RxBatch, system=RX_SYSTEM, user=text, task="prescribe"),
                                        {"model_calls": 1}))
        synth_meta = dict(r.meta) | {"replaced": [t for t, p in r.picks.items() if p.reason.startswith(RULE_REPLACED)]}
        for k, t in synth.items():
            key = f"{k[0]}|{k[1]}"
            picked = list((r.picks.get(t.target).action_ids if r.picks.get(t.target) else []))
            cl, rest = code_order(t, picked)
            pools[key] = len(cl)
            random_pools[key] = [a.action_id for a in ref.actions if _fits_type(a, t)]
            rankings[AI][key] = (picked + rest)[:3]
            rankings["규칙 기반"][key] = [a.action_id for a in rule_ranking(t, ref, lib_cases)][:3]

    # 4. 원인 적중: 평가 회차 자유응답을 평가 전용으로 원인 코딩
    eval_codes: dict[str, set[str]] = {}
    eval_rows = [x for r in eval_rounds for x in rows.get(r, [])]
    if eval_rows:
        col = collect_items(eval_rows, [], ctx.get("table:customers") or [], masker=masker)
        if col.items:
            run = code_items(col.items, call=lambda schema, system, user: ctx.structured(schema, system=system, user=user),
                             codebook=ref.cause_codes, batch_size=s.cause_batch_size, max_workers=2)
            for x in expand_same_text(run.results, col.items):
                if x.customer_code and x.codes:
                    eval_codes.setdefault(str(x.customer_code), set()).update(h.code for h in x.codes)
    train_codes: dict[str, Counter] = {}
    for x in ctx.get("cause_codes") or []:
        if x.get("customer_code") and x.get("codes"):
            train_codes.setdefault(str(x["customer_code"]), Counter()).update(h["code"] for h in x["codes"])
    prescribed_ai = {t: f.get("cause_codes") or [] for t, f in dec.items() if f.get("action") == CONFIRM}
    prescribed_rule = {t: [sorted(train_codes[t].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]]
                       for t in prescribed_ai if train_codes.get(t)}
    type_codes = {t: [c.code_id for c in ref.cause_codes if c.code_id != "C99" and applies_to(c, t)] for t in ATYPES}

    inp = ev.EvalInput(accounts=accounts, cap=int(cands.get("cap") or 0), metric_drop=ref.th.ratio(K.METRIC_DROP),
                       cases=cases, rankings=rankings, pools=pools, random_pools=random_pools,
                       prescribed={AI: prescribed_ai, "규칙 기반": prescribed_rule},
                       eval_causes={k: sorted(v) for k, v in eval_codes.items()}, type_codes=type_codes)
    rep = ev.evaluate_all(inp)
    rep["fallbacks"] = _rule_fallbacks(ctx, synth_meta)
    rep.update(method=method, eval_rounds=eval_rounds, notes=notes, slide=ev.slide_table(rep),
               orchestrator_mode=(ctx.get("orchestrator_log") or {}).get("mode"))
    out_dir = Path(ctx.config.get("raw_dir") or Path("data/runs") / ctx.run_id / "raw").parent
    try:                                    # 슬라이드용 표 한 장을 실행 폴더에도 (data/ 아래, git에 올라가지 않음)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "eval_slide.md").write_text(ev.slide_markdown(rep["slide"], ev.fallback_notes(rep["fallbacks"]) + ev.setting_notes(rep["fallbacks"]))
                                               + "\n", encoding="utf-8")
        (out_dir / "eval_slide.csv").write_text(ev.slide_csv(rep["slide"]), encoding="utf-8-sig")
        rep["slide_files"] = [str(out_dir / "eval_slide.md"), str(out_dir / "eval_slide.csv")]
    except OSError as e:
        notes.append(f"슬라이드용 표 파일을 쓰지 못함: {e}")
    sel = rep["selection"]["methods"]
    msg = (f"평가({method}). 숨은 문제 찾기 정밀도 사각지대 {sel['사각지대 점수 상위']['precision']['text']}, 만족도 낮은 순 "
           f"{sel['설문 만족도 낮은 순']['precision']['text']}. 처방 적중(첫 번째) AI {rep['rx']['methods'][AI]['top1']['text']}, "
           f"규칙 기반 {rep['rx']['methods']['규칙 기반']['top1']['text']}. 원인 적중 AI {rep['cause']['methods'][AI]['hit']['text']}")
    return StepResult.next(msg, eval_report=rep, eval_input=inp.model_dump(), eval_cases=eval_cases,
                           eval_cause_codes={k: sorted(v) for k, v in eval_codes.items()})



RULE_REPLACED = "AI 고르기가 검사를 통과하지 못해"


def _rule_fallbacks(ctx: Context, synth_meta: dict) -> list[dict]:
    """평가에 쓴 LLM 판단 중 규칙으로 대신 돈 것. 성과판과 슬라이드 표에 '규칙 대체로 낸 결과'로 표시한다.
    rows는 그 판단에 기대는 슬라이드 행(agent: 에이전트 판단과 무응답 정답, rx: 처방 적중, cause: 원인 적중)."""
    out = []
    olog = ctx.get("orchestrator_log") or {}
    deps = ["agent", "cause"]
    if olog.get("mode") == "규칙":
        out.append({"step": "orchestrate", "rows": deps, "kind": "setting",
                    "text": "오케스트레이터를 규칙 모드로 돌림(LLM 에이전트가 아님). 에이전트 판단 행은 규칙 오케스트레이터의 결정"})
    elif olog.get("fallback_batches"):
        out.append({"step": "orchestrate", "rows": deps,
                    "text": f"오케스트레이터 에이전트가 실패해 규칙으로 대신한 묶음 {olog['fallback_batches']}개"})
    rlog = ctx.get("rx_log") or {}
    if rlog.get("mode") == "규칙":
        out.append({"step": "prescribe", "rows": ["rx"], "kind": "setting", "text": "처방 고르기(M9)를 규칙으로 돌림"})
    else:
        fb = [m for m in rlog.get("batches") or [] if m.get("fallback")]
        repl = sorted({p["target"] for p in ctx.get("prescriptions") or []
                       if (p.get("reason") or "").startswith(RULE_REPLACED)})
        if fb:
            out.append({"step": "prescribe", "rows": ["rx"],
                        "text": f"처방 고르기(M9) 모델 호출이 실패해 규칙으로 대신한 묶음 {len(fb)}개"})
        if repl:
            out.append({"step": "prescribe", "rows": ["rx"],
                        "text": f"처방 고르기(M9)가 검사를 통과하지 못해 기본 템플릿으로 대신한 대상 {len(repl)}곳"})
    if synth_meta.get("fallback") or synth_meta.get("mode") not in (None, "AI"):
        out.append({"step": "evaluate", "rows": ["rx"], "text": "평가용 처방 고르기가 규칙으로 돌았음"})
    elif synth_meta.get("replaced"):
        out.append({"step": "evaluate", "rows": ["rx"],
                    "text": f"평가용 처방 고르기가 검사를 통과하지 못해 기본 템플릿으로 대신한 (원인, 유형) "
                            f"{len(synth_meta['replaced'])}개"})
    return out


def actionplan(ctx: Context) -> StepResult:
    """액션플랜과 승인 ② (M16). M9의 AI 처방을 승인 단위로 묶고 안내문 초안을 붙인다. 승인은 영업 팀장.
    반려하면 반려한 처방만 사유를 붙여 M9가 그 액션을 빼고 한 번 다시 고른다. 두 번째 반려나 남은 후보가 없으면 보류."""
    from datetime import date

    from axagent.decide import actionplan as ap
    from axagent.decide.prescribe import (
        AI, OVER_LIMIT, SELECTED, SYSTEM as RX_SYSTEM, Assumptions, Prescription, RxBatch, Target, apply_limits,
        discount_rules, limits_of, make_prescriptions, run_batch, type_averages,
    )
    from axagent.review.cards import actionplan_card

    ref = load_refdata(ctx.config.get("assets_dir"))
    rx = ctx.get("action_rx") or ctx.get("prescriptions") or []
    if not any(p.get("status") == SELECTED for p in rx):
        return StepResult.go("action_finalize", "승인 ②에 올릴 처방 없음 (선택된 처방이 없음)", action_rx=rx,
                             action_units=[], action_log={"units": 0})
    targets = {t.target: t for t in (Target.model_validate(x) for x in ctx.get("rx_targets") or [])}
    history: dict[str, dict] = dict(ctx.get("action_history") or {})
    decisions: dict[str, dict] = dict(ctx.get("action_decisions") or {})
    prev = [ap.Unit.model_validate(u) for u in ctx.get("action_units") or []]
    rework_log: list[dict] = list(ctx.get("action_rework_log") or [])
    fb = ctx.feedback()
    asm = Assumptions(ref, ctx.config.get("assumption_overrides"))
    asm.retention = _retention(ctx, ref)               # 36부: 스위치가 꺼져 있으면 None(예전 계산 그대로)
    limits = limits_of(asm)
    share, banned = discount_rules(ref)
    rx_log = ctx.get("rx_log") or {}
    today = date.fromisoformat(rx_log.get("today") or date.today().isoformat())
    lib = ctx.get("case_library") or {}
    cases = lib.get("cases") or ctx.get("cases") or []
    use_ai = ctx.config.get("prescriber", "ai") == "ai"
    t0 = time.perf_counter()
    cost0 = (ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0

    def ask_rx(text):                   # 다시 고르기는 처방 조합 단계의 모델과 설정으로
        return ctx.structured(RxBatch, system=RX_SYSTEM, user=text, task="prescribe"), {"model_calls": 1}

    # 안내문은 고객이 읽는 글이라 gpt-5(단계별 모델 설정). 실패하면 기본 모델(mini)로 한 번 넘어가고 기록한다
    ask_notice, notice_fallbacks, notice_model, notice_fallback_model = _asker_with_fallback(
        ctx, ap.NOTICE_SYSTEM, ap.NoticeBatch, "actionplan")

    rejected = ap.rejections_of(prev, decisions, fb) if prev else {}
    if rejected:
        now = time.time()
        by_unit = {u.unit_id: u for u in prev}
        who = {uid: (decisions.get(uid) or {}).get("by") or roles.LEAD for uid in rejected}
        exclude, reasons, hold = ap.rework_plan(prev, rejected, ref.th.int(K.MAX_REVISIONS))
        items = {i.item_id: (uid, i) for uid in rejected for i in by_unit[uid].items}
        rxs = [Prescription.model_validate(p) for p in rx]

        def note(iid: str) -> dict:
            uid, it = items[iid]
            return {"by": who[uid], "reason": rejected[uid], "at": now, "action": it.action_id,
                    "action_name": it.action_name, "unit": uid}

        for p in rxs:
            iid = f"{p.target}|{p.action_id}"
            if iid in hold:
                p.status = ap.HELD_REJECTED
                p.notes.append(f"다시 고른 처방이 또 반려돼 보류: {rejected[items[iid][0]]}")
                h = history.setdefault(iid, {"rework": items[iid][1].rework, "rejections": []})
                h["rejections"] = list(items[iid][1].rejections) + [note(iid)]
                rework_log.append(note(iid) | {"target": p.target, "result": ap.HELD_REJECTED})
        if exclude:
            res = run_batch(0, [targets[t] for t in exclude if t in targets], ref=ref, cases=cases, asm=asm,
                            today=today, type_avg=type_averages(list(targets.values())),
                            ask=ask_rx if use_ai else None, exclude=exclude,
                            feedback={t: f"승인 ② 반려 사유: {r}" for t, r in reasons.items()})
            new = make_prescriptions(AI, list(res.picks.values()), targets, ref, cases, asm, today,
                                     type_averages(list(targets.values())))
            fresh = {(q.target, q.action_id) for q in new}
            # 반려한 처방은 빼고, 한도로 보류돼 있던 같은 액션은 새로 고른 처방으로 바꾼다(한도는 아래에서 다시 맞춤)
            kept = [p for p in rxs if not (p.target in exclude and p.status == SELECTED and p.action_id in exclude[p.target])
                    and not (p.target in exclude and p.status == OVER_LIMIT and (p.target, p.action_id) in fresh)]
            have = {(p.target, p.action_id) for p in kept}
            add = [p for p in new if (p.target, p.action_id) not in have]
            for p in rxs:
                if p.target in exclude and p.action_id in exclude[p.target] and p.status == SELECTED:
                    iid = f"{p.target}|{p.action_id}"
                    if iid not in items:
                        continue
                    alt = [q for q in add if q.target == p.target]
                    if not alt:                          # 뺀 뒤 남은 후보가 없으면 보류
                        p.status = ap.HELD_REJECTED
                        p.notes.append(f"반려 뒤 남은 후보가 없어 보류: {rejected[items[iid][0]]}")
                        kept.append(p)
                        history[iid] = {"rework": items[iid][1].rework + 1,
                                        "rejections": list(items[iid][1].rejections) + [note(iid)]}
                        rework_log.append(note(iid) | {"target": p.target, "result": ap.HELD_REJECTED})
                        continue
                    for q in alt:
                        q.notes.append(f"승인 ② 반려 뒤 다시 고름 ({p.action_id} {p.action_name} 대신). "
                                       f"반려 사유: {rejected[items[iid][0]]}")
                        history[f"{q.target}|{q.action_id}"] = {
                            "rework": items[iid][1].rework + 1,
                            "rejections": list(items[iid][1].rejections) + [note(iid)]}
                    rework_log.append(note(iid) | {"target": p.target,
                                                   "result": ", ".join(f"{q.action_id} {q.action_name}" for q in alt)})
            rxs = kept + add
            limit_notes = ("처방용 영업 방문 한도", "월 개인 발송 한도", "함께 쓸 할인 아닌", "한 고객 처방 안의 할인")
            for p in rxs:                        # 한도는 처음부터 다시 맞춘다 (반려 보류와 막힘은 그대로)
                if p.status == OVER_LIMIT:
                    p.status = SELECTED
                p.notes = [n for n in p.notes if not n.startswith(limit_notes)]
            apply_limits(rxs, limits, discount_share=share, discount_only_banned=banned)
        rx = [p.model_dump() for p in rxs]
    units = ap.build_units(rx, ref, history)
    sig = {u.unit_id: u.signature for u in prev}
    same = {u.unit_id for u in units if sig.get(u.unit_id) == u.signature}
    decisions = {k: v for k, v in decisions.items() if k in same and v.get("decision") == ap.APPROVED}
    old_notice = {u.unit_id: u.notice for u in prev}
    todo = [u for u in units if u.unit_id not in same or not old_notice.get(u.unit_id, ap.Notice()).status]
    for u in units:
        if u not in todo:
            u.notice = old_notice[u.unit_id]
    route_checked = ap.flag_routes(units, has_memos=bool(ctx.get("table:sales_memos")))
    rec = ap.recipients(ctx.get("table:customers") or [], ctx.get("table:consent") or [])
    round_ = str((ctx.get("summary_list") or {}).get("diagnosis_round") or "")
    controls = ap.assign_controls(units, rec["agreed"], share=ref.th.ratio(K.CONTROL_SHARE),
                                  min_n=ref.th.int(K.CONTROL_MIN), round_=round_)
    use_notice_ai = ctx.config.get("notice_writer", "ai") == "ai"
    nlog = ap.draft_notices(todo, targets, ref, ask=ask_notice if use_notice_ai else None, asm=asm,
                            values=ap.notice_values(ref, ctx.config.get("notice_values")))
    nlog.update(model=notice_model if use_notice_ai else None, fallback_model=notice_fallback_model,
                fallbacks=notice_fallbacks)
    held = ap.held_items(rx)
    log = {"units": len(units), "bundles": sum(u.mode == ap.BUNDLE for u in units),
           "singles": sum(u.mode == ap.SINGLE for u in units), "notices": nlog, "drafted": [u.unit_id for u in todo],
           "rejected": rejected, "held": held, "route_check": route_checked, "controls": controls,
           "seconds": round(time.perf_counter() - t0, 2),
           "cost": round(((ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0) - cost0, 4)}
    from axagent.decide import retention as _rt

    keep = {f"{p['target']}|{p['action_id']}": _rt.effect_text(p["numbers"]["effect_lo"], p["numbers"]["effect_hi"],
                                                              p["numbers"]["effect_basis"])
            for p in rx if _rt.is_retention_basis((p.get("numbers") or {}).get("effect_basis"))}   # 36부: 켜졌을 때만 생김
    card = actionplan_card(units, held, asm=asm, limits=limits, rework_log=rework_log, notice_log=nlog,
                           step=ctx.step, approver=roles.LEAD, carried=decisions, retention_lines=keep or None)
    msg = (f"승인 ② 단위 {len(units)}개 (묶음 {log['bundles']}개, 비용 처방 건별 {log['singles']}건). "
           f"안내문 확인 필요 {len(nlog['needs_check'])}개, 안내문 없음 {len(nlog['no_template'])}개. "
           f"보류 {len(held)}건")
    if route_checked:
        msg += f". [확인 필요] 영업 메모 표가 없어 실행 방식 '영업'인 단위 {len(route_checked)}개에 실행 경로 확인 필요"
    if controls:
        msg += ". " + ", ".join(f"{seg} 대조군 {n}명은 이번 달 어떤 안내문도 받지 않음" for seg, n in controls.items())
    if notice_fallbacks:
        msg += f". [확인 필요] 안내문 모델 {notice_model}가 실패해 {notice_fallback_model}로 채움"
    if blocked := [u.unit_id for u in units if ap.notice_blocked(u)]:
        msg += f". 안내문 빈칸이나 검사 걸림으로 승인할 수 없는 단위 {len(blocked)}개 (칸을 채우면 열림)"
    if rejected:
        msg += f". 반려 {len(rejected)}개 반영: " + "; ".join(
            f"{r['target']} {r['action']}→{r['result']}" for r in rework_log[-len(rejected) * 3:] if r.get("at"))
    if nlog.get("error"):
        msg += f". [확인 필요] 안내문 빈칸 채우기 실패({nlog['error'][:80]}), 빈칸을 확인 필요로 둠"
    r = StepResult.next(msg, action_rx=rx, action_units=[u.model_dump() for u in units], action_history=history,
                        action_decisions=decisions, action_log=log, action_rework_log=rework_log)
    r.artifacts[card_key(ctx.step)] = card.model_dump()
    r.approval_summary = "처방 실행을 승인해 주세요 (승인 ②)\n" + "\n".join(
        f"{u.title()} · 비용 {u.cost_total:,.0f}원 · 안내문 {u.notice.title or u.notice.status}" for u in units)
    return r


def _with_timing(p: dict[str, Any], timing_of: dict[tuple, Any]) -> dict[str, Any]:
    """24부: 처방 단계가 붙인 실행 권장 시기(섹터를 켠 실행만 있음)를 검토 뒤 처방에도 남긴다. 없으면 예전 그대로."""
    tm = timing_of.get((p.get("target"), p.get("action_id")))
    return {**p, "timing": tm} if tm else p


def sector_plan(ctx: Context, units: list[Any]) -> dict[str, Any]:
    """24부: 액션플랜의 섹터 칸, 섹터별 사용량(실행 한도는 회사 전체 하나), 개인 고객 원인 × 상황 × 단계 묶음."""
    from axagent.sectors import SK, load_book
    from axagent.sectors import people as pp
    from axagent.sectors import plan as spl

    ref = load_refdata(ctx.config.get("assets_dir"))
    book = load_book(ctx.config.get("assets_dir"))
    assign = ctx.get("sector_assign") or {}
    by_type = {i.customer_type: i.sector for i in book.industries if i.customer_type}
    causes: dict[str, list[str]] = {}
    for x in ctx.get("cause_codes") or []:
        if x.get("customer_code"):
            causes.setdefault(str(x["customer_code"]), []).extend(h["code"] for h in x.get("codes") or [] if h.get("code"))
    occ = pp.main_occasion(ctx.get("occasion_codes") or [])
    names = {o.code: o.name for o in book.occasions}
    groups = spl.personal_groups(units, causes, occ, ctx.get("purchase_stages") or {}, names, ref.all_actions,
                                 int(SK.get(ref.th, SK.GROUP_MIN)))
    return {"sector_rows": spl.unit_sector_rows(units, assign, by_type),
            "personal_groups": [{k: v for k, v in g.items() if k != "people"} for g in groups]}


def action_finalize(ctx: Context) -> StepResult:
    """승인 ② 뒤 액션플랜 확정 (M16). 수신 동의 확인(개인 고객만, 정보 없으면 제외)과 담당자별 실행 표.
    실명 복원은 화면 표시와 내보내기 때만 한다(여기 저장하는 표는 코드 그대로)."""
    from axagent.decide import actionplan as ap

    all_units = [ap.Unit.model_validate(u) for u in ctx.get("action_units") or []]
    # 빈칸이 남았거나 검사에 걸린 안내문은 고객에게 나가지 않게 액션플랜에서 뺀다(터미널에서 승인한 경우까지 막음)
    stuck = [(u, ap.notice_blocked(u)) for u in all_units if ap.notice_blocked(u)]
    units = [u for u in all_units if not ap.notice_blocked(u)]
    decisions = ctx.get("action_decisions") or {}
    appr = next((a for a in reversed(ctx.store.approvals(ctx.run_id)) if a["step"] == "actionplan"
                 and a["status"] == "approved"), None)
    approver = (appr or {}).get("decided_by") or roles.LEAD
    rec = ap.recipients(ctx.get("table:customers") or [], ctx.get("table:consent") or [])
    rows = ap.plan_rows(units, decisions, rec, approver)
    held = ap.held_items(ctx.get("action_rx") or []) + [
        {"target": ", ".join(u.targets), "action_id": u.action_id, "action_name": u.action_name,
         "status": "보류(안내문 빈칸)", "notes": [why]} for u, why in stuck]
    send, control, send_notes = ap.send_lists(units, load_refdata(ctx.config.get("assets_dir")))
    plan = {"rows": rows, "recipients": rec, "held": held, "approved_by": approver,
            "rework_log": ctx.get("action_rework_log") or [], "units": len(units), "send_list": send,
            "control_list": control, "send_notes": send_notes}
    if (edits := ctx.get("case_edits")):     # 8부: 돌파구에서 '우리 방식으로 고친' 추천. 원래 추천과 고친 글을 둘 다 남긴다
        plan["case_notes"] = [{"group": gid, **e} for gid, e in sorted(edits.items())]
    from axagent.sectors import enabled as sectors_on

    if sectors_on(ctx.config) and ctx.get("sector_assign"):          # 24부: 섹터별로 묶어 보이기와 개인 고객 묶음
        plan.update(sector_plan(ctx, units))
    sends = any(r["실행 방식"] == "발송" and r["고객 유형"] == ap.PERSONAL for r in rows)
    msg = f"액션플랜 {len(rows)}건 확정 (승인 {approver}). 보류 {len(held)}건"
    if stuck:
        msg += f". [확인 필요] 안내문 빈칸이 남아 뺀 단위 {len(stuck)}개"
    if sends:
        msg += (f". 개인 고객 발송 목록 {len(send)}건(회사 고객 ID만), 대조군 {len(control)}건. 수신 동의 "
                f"{len(rec['agreed'])}명 (세그먼트 {rec['segment_total']}명 중 동의 안 함 {len(rec['refused'])}명, "
                f"동의 정보 없음 {len(rec['unknown'])}명 뺌)")
    return StepResult.next(msg, action_plan=plan)


def survey_export(ctx: Context) -> StepResult:
    """승인 ① 뒤 설문 내보내기와 현장 응답 준비. 회사 설문 도구에 올릴 엑셀과 CSV(개인정보 없음)를 실행 폴더에 쓰고,
    현장 응답 화면(`axagent respond`)이 쓸 열쇠를 만든다(거래처 모두, 개인 고객은 수신 동의만)."""
    from axagent.decide import survey_export as sx
    from axagent.ingest import field

    qs = ctx.get("questionnaire") or []
    rows, notes = sx.export_rows(qs, ctx.run_id, sx.known_names(ctx.get))
    bank = sx.bank_rows(qs, ctx.run_id)
    out_dir = Path(ctx.config.get("raw_dir") or Path("data/runs") / ctx.run_id / "raw").parent
    files = []
    try:                                    # 실행 폴더(data/ 아래, git에 올라가지 않음)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "다음회차_설문.csv").write_text(sx.to_csv(rows), encoding="utf-8-sig")
        (out_dir / "다음회차_설문.xlsx").write_bytes(sx.to_xlsx(rows))
        (out_dir / "다음회차_선택지코드.csv").write_text(sx.to_csv(bank, sx.BANK_COLS), encoding="utf-8-sig")
        files = [str(out_dir / "다음회차_설문.xlsx"), str(out_dir / "다음회차_설문.csv"),
                 str(out_dir / "다음회차_선택지코드.csv")]
    except OSError as e:
        notes.append(f"설문 파일을 쓰지 못함: {e}")
    book = ResponseBook.load(ctx.get)
    rnd = field.next_round([str(r) for r in book.order])
    access = ctx.get("field_access") or field.make_access(ctx.get("table:customers") or [],
                                                          ctx.get("table:consent") or [])
    surveys = sorted({r["설문 ID"] for r in rows})
    msg = (f"설문 내보내기: 설문 {len(surveys)}종, 문항 {len(rows)}개 (엑셀, CSV). 현장 응답 열쇠 {len(access['keys'])}개 "
           f"(거래처와 수신 동의 개인 고객), 다음 회차 {rnd}")
    if notes:
        msg += ". [확인 필요] " + "; ".join(notes)
    return StepResult.next(msg, survey_export={"rows": rows, "bank": bank, "notes": notes, "files": files,
                                               "round": rnd}, field_access=access)

def build_pipeline() -> Pipeline:
    prep, collect, analysis, judge = "0단계 데이터 준비", "2단계 배포와 취합", "3단계 분석", "4단계 판단과 검토"
    next_survey = "1단계 설문 생성 (다음 회차)"
    plan_stage = "5단계 액션플랜과 승인"
    return Pipeline("survey", [
        Step("ingest", ingest, description="파일 저장과 읽기", stage=prep),
        Step("map", map_columns, requires_approval=True, description="열 매핑 제안과 확인", approver=roles.DATA,
             stage=prep),
        Step("build", build, description="표준 테이블 생성", stage=prep),
        # 판정이 틀렸다면 대개 매핑(고객 코드, 고객 유형 열)이 틀린 것이라 매핑으로 돌아간다
        Step("profile", profile, requires_approval=True, on_reject="map", description="데이터 모드와 기간",
             approver=roles.DATA, stage=prep),
        Step("knowledge", knowledge, requires_approval=True, description="지식 추출과 일부 확인", approver=roles.SALES,
             stage=prep),
        Step("knowledge_finalize", knowledge_finalize, description="사람 확인 반영과 사례집", stage=prep),
        Step("responses", responses, description="응답 테이블과 품질 필터", stage=collect),
        # 반려하면 의견을 붙여 같은 단계를 다시 부른다
        Step("cause_coding", cause_coding, requires_approval=True, description="원인 코딩과 일부 확인",
             approver=roles.SALES, stage=collect),
        Step("cause_finalize", cause_finalize, description="사람 확인 반영과 원인 집계", stage=collect),
        Step("sectors", sectors_step, description="섹터·세부 업종 분류와 업종 지수", stage=analysis,
             enabled=lambda cfg: _sectors_on(cfg), quiet_when_off=True),
        Step("analyze", analyze, description="사각지대 점수와 요약 목록", stage=analysis),
        Step("breakthrough", breakthrough, description="사례 조사 (시장 사례와 회사 안 회복 사례)", stage=analysis),
        Step("changes", changes, description="지난번과 달라진 점 (이어 붙이기 실행만)", stage=analysis,
             enabled=lambda cfg: bool(cfg.get("base_run"))),
        # 결정 뒤 승인은 두지 않는다. 고객에게 나가는 일은 승인 ②(M16)와 인터뷰(M17)에서 사람이 정한다
        Step("orchestrate", orchestrate, description="오케스트레이터 결정", stage=judge),
        # 인터뷰(M17). 대상이 있으면 영업 담당자가 마감할 때까지 기다리고, 결과를 결정에 반영한 뒤 처방으로 간다
        Step("interview", interview, requires_approval=True, description="인터뷰 진행과 마감", approver=roles.SALES,
             stage=judge),
        Step("interview_finalize", interview_finalize, description="인터뷰 결과를 결정에 반영 (D4)", stage=judge),
        Step("prescribe", prescribe, description="처방 조합", stage=judge),
        Step("card", card, description="처방 카드", stage=judge),
        Step("review", review, description="검토 에이전트", stage=judge),
        # 평가 회차 자료는 이 단계만 읽는다. 결정 단계들 뒤에 두고, 결과를 앞 단계로 되돌리지 않는다
        Step("evaluate", evaluate, description="평가 (마지막 회차, AI와 규칙 기반, 무작위 비교)", stage=judge),
        # 처방 실행 승인(승인 ②). 반려하면 반려한 처방만 M9가 다시 고르고, 같은 단계에서 다시 승인을 받는다
        Step("actionplan", actionplan, requires_approval=True, description="액션플랜과 실행 승인 (승인 ②)",
             approver=roles.LEAD, stage=plan_stage, max_visits=6),
        Step("action_finalize", action_finalize, description="수신 동의 확인과 액션플랜 확정", stage=plan_stage),
        # 다음 회차 설문. 배포는 영업 팀장이 승인(승인 ①). 반려하면 의견을 붙여 같은 단계를 다시 부른다
        Step("questionnaire", questionnaire, requires_approval=True, description="다음 회차 설문 생성과 배포 승인",
             approver=roles.LEAD, stage=next_survey),
        Step("survey_export", survey_export, description="설문 내보내기와 현장 응답 준비", stage=next_survey),
    ])
