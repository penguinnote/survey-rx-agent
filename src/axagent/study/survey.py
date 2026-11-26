"""조사 설정과 설문 초안, 갈림길, 검사, 공개 (설계 A-2~A-4).

- 문항 조건은 코드가 평가하는 단순 규칙: [{"qid", "options", "mode": 포함|제외}] 여러 개는 모두 맞아야 함(AND).
  모두 고르기 답은 '포함'이면 고른 것 중 하나라도 목록에 있을 때, '제외'면 하나도 없을 때 맞음.
- 갈라지는 문항은 15번 뒤. 두 묶음에 해당하면 응답자 열쇠와 씨앗으로 하나를 고른다(같은 응답자면 같은 묶음).
- 검사는 기존 check_question(해요체, 금지 표현, 물음표 둘, 글자 수, 보기, 기존 문항과 겹침)과 새 검사.
"""

from __future__ import annotations

import copy
import hashlib
import re
from datetime import date, timedelta
from typing import Any

from axagent.study import assets as A

DEFAULT_SEED = 20261124


def default_config(business: str = "인스탁스") -> dict:
    """시연 기본값(A-3): 인스탁스, 주 역할 브랜딩, 함께 볼 역할 영업과 MD, 탐색, 기준선, 채널 셋, 기간 1주, 예산 3,000만 원(가정)."""
    b = A.businesses()[business]
    ch = A.channels()
    names = ["외부 모집", "자사몰", "행사장 태블릿"]
    return {
        "business": business, "product": b["product"], "main_role": "브랜딩 마케터", "co_roles": ["영업 담당자", "MD"],
        "purpose": "탐색", "candidates": [], "segments": list(b["segments"]),
        "channels": [{"name": n, "exposed": ch[n]["exposed"], "tablet": ch[n]["tablet"], "extension": ch[n]["extension"]}
                     for n in names],
        "stage": "기준선", "campaign_start": "2026-12-01", "campaign_end": "2026-12-25",
        "start_date": "2026-11-17", "weeks": 1, "budget": 30_000_000, "budget_assumed": True,
        "target_delta": 0.08, "base_rate": 0.14, "base_rate_source": "가정",
        "references": [], "seed": DEFAULT_SEED,
    }


def roles_on(config: dict) -> set[str]:
    return {A.ROLE_SHORT[r] for r in [config.get("main_role"), *config.get("co_roles", [])] if r in A.ROLE_SHORT}


def channel_warnings(config: dict) -> list[str]:
    chs = config.get("channels") or []
    out = []
    if chs and all(c.get("exposed") for c in chs):
        out.append("기존 고객 쏠림, 상기율 측정 불가")
    if any(c.get("extension") for c in chs):
        out.append("외부 모집은 확장 범위(실제 모집 연동 없음)")
    return out


def stage_of(day: str, config: dict) -> str:
    """응답 날짜로 조사 단계 자동 지정."""
    s, e = config.get("campaign_start"), config.get("campaign_end")
    if s and day < s:
        return "기준선"
    if e and day > e:
        return "종료 후"
    return "캠페인 중" if s else config.get("stage", "기준선")


def week_of(day: str, config: dict) -> int:
    d0 = date.fromisoformat(config.get("start_date") or day)
    return (date.fromisoformat(day) - d0).days // 7 + 1


def dates(config: dict) -> list[str]:
    d0 = date.fromisoformat(config["start_date"])
    return [(d0 + timedelta(days=i)).isoformat() for i in range(7 * int(config.get("weeks") or 1))]


# --------------------------------------------------------------------------- 초안
def build_draft(config: dict) -> list[dict]:
    """설정에서 설문 초안. 고정 문항은 잠금, 12번은 조사 목적에 따라(탐색은 가치 보기, 검증은 메시지 후보), 역할의 갈라지는 문항만."""
    p = A.pack(config["business"])
    on = roles_on(config)
    out = []
    for q in p["questions"]:
        q = copy.deepcopy(q)
        q.setdefault("condition", [])
        q["locked"] = q.get("source") == A.FIXED
        if q["locked"]:
            q["lock_reason"] = "캠페인 전후 비교용"
        if q.get("slot") == "가치" and config.get("purpose") == "검증":
            v = p.get("validation_q12") or {}
            cands = [c for c in config.get("candidates") or [] if c.strip()][:4]
            q.update({"text": v.get("text", q["text"]), "qtype": v.get("qtype", "객관식"), "options": cands + ["해당 없음"],
                      "why": v.get("why", ""), "slot": "메시지", "max_pick": 1, "exclusive": ["해당 없음"]})
            q["uses"] = {"metric": "메시지 공감도", "roles": ["브랜딩"]}
        out.append(q)
    for b in p.get("branches", []):
        if not set(b["roles"]) & on:
            continue
        for q in b["questions"]:
            q = copy.deepcopy(q)
            q.update({"branch": b["bid"], "branch_name": b["name"], "branch_roles": b["roles"], "condition": b["condition"],
                      "source": A.FIXED, "locked": True, "lock_reason": "캠페인 전후 비교용", "audience": f"{b['name']}(해당자만)"})
            out.append(q)
    return out


def order(questions: list[dict]) -> list[dict]:
    """응답 순서: 공통 문항(번호 순), 추가 문항(15번 뒤), 갈라지는 문항."""
    common = [q for q in questions if not q.get("branch") and not q.get("added")]
    added = [q for q in questions if q.get("added")]
    branch = [q for q in questions if q.get("branch")]
    return sorted(common, key=lambda q: q.get("no") or 99) + added + branch


# --------------------------------------------------------------------------- 조건과 경로
def _vals(v: Any) -> list[str]:
    if v is None or v == "":
        return []
    return list(v) if isinstance(v, list) else [v]


def cond_ok(cond: list[dict], answers: dict) -> bool | None:
    """조건이 맞으면 True, 아니면 False, 아직 답하지 않은 문항에 달렸으면 None."""
    for c in cond or []:
        if c["qid"] not in answers:
            return None
        got = set(_vals(answers.get(c["qid"])))
        hit = bool(got & set(c["options"]))
        if (c.get("mode", "포함") == "포함") != hit:
            return False
    return True


def branch_of(questions: list[dict], answers: dict, key: str, seed: int = DEFAULT_SEED) -> str | None:
    """해당하는 갈라지는 묶음. 둘 이상이면 응답자 열쇠와 씨앗으로 하나(같은 응답자면 같은 묶음)."""
    seen: dict[str, list] = {}
    for q in questions:
        if q.get("branch"):
            seen.setdefault(q["branch"], q["condition"])
    ok = [b for b, c in seen.items() if cond_ok(c, answers)]
    if not ok:
        return None
    if len(ok) == 1:
        return ok[0]
    h = int(hashlib.sha256(f"{seed}|{key}".encode()).hexdigest(), 16)
    return sorted(ok)[h % len(ok)]


def terminated(q: dict, answers: dict) -> bool:
    return bool(set(_vals(answers.get(q["qid"]))) & set(q.get("terminate_if") or []))


def sequence(questions: list[dict], answers: dict, key: str = "", seed: int = DEFAULT_SEED) -> list[dict]:
    """지금까지의 답으로 정해지는 문항 순서. 아직 모르는 조건의 문항에서 멈춘다(답하면 다시 부름)."""
    out = []
    branch_known = False
    bid = None
    for q in order(questions):
        if q.get("branch"):
            if not branch_known:
                deps = {c["qid"] for b in questions if b.get("branch") for c in b["condition"]}
                if not deps <= set(answers):
                    break
                bid, branch_known = branch_of(questions, answers, key, seed), True
            if q["branch"] != bid:
                continue
            extra = cond_ok(q.get("extra_condition") or [], answers)    # 갈라지는 문항 안의 조건(C-추가9: 필름 주기가 길 때만 망설이는 이유)
            if extra is None:
                out.append(q)
                break
            if extra:
                out.append(q)
            continue
        ok = cond_ok(q.get("condition") or [], answers)
        if ok is None:
            out.append(q)                  # 앞 문항 답을 기다림(실제로는 앞 문항이 먼저 오므로 생기지 않음)
            break
        if ok:
            out.append(q)
            if terminated(q, answers):
                break
    return out


def full_path(questions: list[dict], answers: dict, key: str = "", seed: int = DEFAULT_SEED) -> list[str]:
    return [q["qid"] for q in sequence(questions, answers, key, seed)]


def seconds_of(qtype: str) -> int:
    from axagent.decide.questionnaire import seconds_of as so
    from axagent.refdata import load_refdata

    return so(qtype, _ref())


_REF: list = []


def _ref():
    if not _REF:
        from axagent.refdata import load_refdata

        _REF.append(load_refdata())
    return _REF[0]


def path_seconds(questions: list[dict], qids: list[str]) -> int:
    by = {q["qid"]: q for q in questions}
    return sum(seconds_of(by[q]["qtype"]) for q in qids if q in by)


def paths(questions: list[dict], seed: int = DEFAULT_SEED) -> list[dict]:
    """갈림길 보기: 응답자 유형별 경로, 문항 수, 예상 시간. 조건을 가르는 답(4번 두 브랜드, 6번 단계, 10번 계획, 14세 미만)을 모두 돈다."""
    qs = {q["qid"]: q for q in questions}
    out = []
    term = next((q for q in order(questions) if q.get("terminate_if")), None)
    if term:
        a = {}
        for q in order(questions):
            a[q["qid"]] = q["terminate_if"][0] if q is term else "x"
            if q is term:
                break
        p = full_path(questions, a)
        out.append({"label": "14세 미만(종료)", "qids": p, "n": len(p), "seconds": path_seconds(questions, p), "branch": None})
    if "Q6" not in qs and "Q10" not in qs and not any(q.get("branch") for q in questions):   # 얕은 묶음: 갈림길 없음
        a = {q["qid"]: (q["options"][1] if q.get("terminate_if") and len(q.get("options", [])) > 1 else "x") for q in questions}
        p = full_path(questions, a)
        out.append({"label": "전원", "qids": p, "n": len(p), "seconds": path_seconds(questions, p), "branch": None})
        return out
    q6 = (qs.get("Q6") or {}).get("options") or [None]
    freq = (qs.get("Q6F") or {}).get("options") or []
    for stage in q6:
        for f in ([freq[0], freq[-1]] if freq and stage == "지금 가지고 있음" else [None]):
            for plan in (True, False):
                for both in (True, False):
                    a = {"Q1": "x", "Q1B": "x", "Q3": "20대", "QG": "여성", "QC": ["알고 있음"],
                         "Q4": ["인스탁스", "폴라로이드"] if both else ["코닥"], "Q5": "x",
                         "QI": "조금 있음", "Q8": ["여행"], "Q9": ["블로그"], "Q10": ["친구나 연인 선물"] if plan else ["계획 없음"],
                         "Q11": "x", "Q12": [], "Q13": "3", "Q14": "3"}
                    if stage:
                        a["Q6"] = stage
                    if f:
                        a["Q6F"] = f
                    for q in questions:                       # 추가 문항 답은 비워 둠(조건만 봄)
                        a.setdefault(q["qid"], a.get(q["qid"], "x"))
                    branches = sorted({q["branch"] for q in questions if q.get("branch") and cond_ok(q["condition"], a)}) or [None]
                    for b in branches:
                        p = [q["qid"] for q in sequence([q for q in questions if not q.get("branch") or q["branch"] == b], a)]
                        label = " · ".join(x for x in [stage or "", f or "", "연말 계획 있음" if plan else "계획 없음",
                                                       "두 브랜드 앎" if both else ""] if x)
                        n = sum(1 for x in p if not qs.get(x, {}).get("same_screen"))      # 한 화면의 두 칸(최초·그 밖 상기)은 한 문항
                        out.append({"label": label, "qids": p, "n": n, "seconds": path_seconds(questions, p),
                                    "branch": next((q["branch_name"] for q in questions if b and q.get("branch") == b), None)})
        if not stage:
            break
    seen, uniq = set(), []
    for p in out:
        k = (p["label"], tuple(p["qids"]))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


# --------------------------------------------------------------------------- 검사
PII = re.compile(r"(이름|성함|연락처|전화번호|휴대폰 번호|핸드폰 번호|주소|이메일|생년월일|주민|계좌)")


def _brand_terms() -> list[str]:
    return sorted({r["term"] for r in A.brand_rows() if r["kind"] in ("브랜드", "회사명") and len(r["term"]) >= 2},
                  key=len, reverse=True)


def checks(questions: list[dict], config: dict, *, pack: dict | None = None) -> list[dict]:
    """공개 전 검사. 막는 것(block)이 하나라도 있으면 공개할 수 없다.
    고정 문항은 기존 문체 검사를 '확인만'(잠금이라 고치지 않음), AI 문항과 담당자 문항은 막음."""
    from axagent.decide.questionnaire import B2C_SURVEY, PLAIN_FORM, QCandidate, check_question

    pack = pack or A.pack(config["business"])
    ref = _ref()
    out: list[dict] = []
    seq = order(questions)
    ids = [q["qid"] for q in seq]
    pos = {q: i for i, q in enumerate(ids)}
    texts = [q["text"] for q in seq]

    def add(qid: str, kind: str, msg: str, block: bool = True) -> None:
        out.append({"qid": qid, "kind": kind, "message": msg, "block": block})

    for q in seq:
        others = [t for t in texts if t != q["text"]]
        if q["qtype"] != "짧은 주관식":
            cand = QCandidate(text=q["text"], qtype=q["qtype"], form=PLAIN_FORM, options=q.get("options") or [],
                              option_codes=[], cause_codes=[])
            res = check_question(cand, B2C_SURVEY, ref, [] if q.get("locked") else others)
            hits = [h for h in res.hits if h.kind not in ("새 문항 주관식",)]
        else:
            from axagent.boundary.style import check_text
            from axagent.decide.questionnaire import STYLE_KIND, banned_hits

            hits = list(check_text(q["text"], STYLE_KIND[B2C_SURVEY], ref.style_patterns).hits) + banned_hits(q["text"], ref)
        for h in hits:
            add(q["qid"], f"기존 검사 · {h.kind}", h.line(), block=not q.get("locked") and h.severity == "다시 쓰기")
        if PII.search(q["text"]):
            add(q["qid"], "개인정보 문항", f"'{PII.search(q['text']).group(0)}'을 묻는 문항은 넣지 않음")
        if q.get("max_pick") and q["qtype"] != "모두 고르기" and q["max_pick"] > 1:
            add(q["qid"], "고르는 수", "최대 고르는 수는 모두 고르기 문항에만")
        for c in (q.get("condition") or []) + (q.get("extra_condition") or []):
            if c["qid"] not in pos or pos[c["qid"]] >= pos[q["qid"]]:
                add(q["qid"], "갈림길 연결", f"조건 문항 {c['qid']}가 앞에 없음(경로가 끝까지 이어지지 않음)")
    # 최초 상기 전 브랜드명 금지
    terms = _brand_terms()
    before = [q for q in seq if q.get("before_brand")]
    for q in before + [{"qid": "첫 화면", "text": pack.get("intro", ""), "options": []}]:
        body = " ".join([q["text"], *q.get("options", [])]).lower()
        hit = next((t for t in terms if t.lower() in body), None)
        if hit:
            add(q["qid"], "최초 상기 전 브랜드명", f"'{hit}'이 브랜드가 보이기 전 화면에 있음")
    # 메시지 동의는 연말 순간 뒤, 모듈은 핵심 뒤(C-추가20)
    if "Q13" in pos and "Q11" in pos and pos["Q13"] < pos["Q11"]:
        add("Q13", "문항 순서", "메시지 동의는 연말 순간 뒤")
    core_pos = [pos[q["qid"]] for q in seq if q.get("part") == "핵심"]
    for q in seq:
        if q.get("part") == "모듈" and core_pos and pos[q["qid"]] < max(core_pos):
            add(q["qid"], "문항 순서", "모듈 문항은 핵심 문항 뒤")
    if not any("14세 미만" in (q.get("terminate_if") or []) for q in seq):
        add("-", "14세 미만 종료", "14세 미만에서 끝나는 문항이 없음")
    cap, maxq = int(pack.get("time_cap_seconds") or 270), int(pack.get("max_per_person") or 17)
    for p in paths(questions):
        if p["n"] > maxq:
            add("-", "경로별 문항 수", f"{p['label']} 경로 {p['n']}문항(최대 {maxq}). AI 문항부터 빼야 공개")
        if p["seconds"] > cap:
            add("-", "응답 시간 상한", f"{p['label']} 경로 {p['seconds']}초(상한 {cap}초). AI 문항부터 빼야 공개")
    return out


def blocking(problems: list[dict]) -> list[dict]:
    return [p for p in problems if p["block"]]


def fit(questions: list[dict], config: dict) -> tuple[list[dict], list[str]]:
    """경로 문항 수와 응답 시간 상한을 넘으면 AI 문항부터(뒤에서부터) 뺀다. 뺀 문항 ID를 돌려준다."""
    pack = A.pack(config["business"])
    cap, maxq = int(pack.get("time_cap_seconds") or 270), int(pack.get("max_per_person") or 17)
    qs, dropped = list(questions), []
    while any(p["n"] > maxq or p["seconds"] > cap for p in paths(qs)):
        ai = [q for q in order(qs) if q.get("source") == A.AI]
        if not ai:
            break
        dropped.append(ai[-1]["qid"])
        qs = [q for q in qs if q["qid"] != ai[-1]["qid"]]
    return qs, dropped


# --------------------------------------------------------------------------- 공개
def access_keys(study_id: str, version: int, config: dict) -> dict:
    seed = config.get("seed", DEFAULT_SEED)
    keys = {c["name"]: hashlib.sha256(f"{seed}|{study_id}|{version}|{c['name']}".encode()).hexdigest()[:10]
            for c in config.get("channels") or []}
    return {"keys": keys}


def respond_url(study_id: str, version: int, channel: str, key: str, base: str = "http://localhost:8502",
                tablet: bool = False) -> str:
    from urllib.parse import quote

    return f"{base}/?s={quote(study_id)}&v={version}&c={quote(channel)}&k={key}" + ("&m=tablet" if tablet else "")


def publish(ss, study_id: str, questions: list[dict], *, note: str = "", now: float | None = None,
            force: bool = False) -> dict:
    """검사를 통과하면 공개(v1, 공개 뒤 고치면 v2…). 막히면 공개하지 않고 문제 목록을 돌려준다."""
    st = ss.get(study_id)
    probs = checks(questions, st["config"])
    if blocking(probs) and not force:
        return {"ok": False, "problems": probs}
    v = ss.save_version(study_id, questions, note=note, now=now)
    acc = access_keys(study_id, v, st["config"])
    ss.publish(study_id, v, acc, now=now)
    ss.log(study_id, "공개", f"질문 버전 v{v} 공개" + (f" · {note}" if note else ""), now=now)
    return {"ok": True, "version": v, "access": acc, "problems": probs}
