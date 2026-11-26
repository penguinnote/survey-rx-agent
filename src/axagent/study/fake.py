"""조사 모드 시연용 가상 LLM 응답기 (llm/demo.py의 demo_provider에 등록). 네트워크 없이 같은 입력이면 같은 답.

실제 모델 자리의 흐름(구조화 출력, 검사, 검토, 규칙 대체)을 끝까지 돌리려고 둔다. 화면과 기록에는 모델 이름 fake-demo가 남는다.
"""

from __future__ import annotations

import json
import re

_TAG = re.compile(r'<data id="([^"]+)"[^>]*>(.*?)</data>', re.S)
PET = ("강아지", "고양이", "반려", "댕댕", "냥이")
SCENE = {"M-PARTY": "연말 파티", "M-XMAS": "크리스마스", "M-FAMILY": "가족 모임", "M-TRIP": "연말 여행", "M-FAN": "공연 날"}
ACT = {"S-HAND": "그 자리에서 한 장씩 나눠요", "S-GIFT": "선물에 바로 붙여요", "S-DIARY": "다이어리에 붙여 간직해요",
       "S-SNS": "찍고 바로 자랑해요", "S-WALL": "벽에 걸어 오래 봐요"}


def cluster(system: str, user: str, schema) -> dict:
    from axagent.study import assets as A
    from axagent.study.cluster import rule_label

    book = A.clusters()
    items = []
    for rid, text in _TAG.findall(user):
        lab = rule_label(text, book)
        kw = [k for c in book if c["cid"] in lab.values() for k in c["keywords"] if k in text]
        q = kw[0] if kw else text[:8]
        new = "반려동물과 찍는 연말" if any(p in text for p in PET) and lab["순간"] == "없음" else ""
        if new and not kw:
            q = next(p for p in PET if p in text)
        items.append({"id": rid, "moment": lab["순간"], "with_whom": lab["함께"], "share": lab["나눔"], "quote": q, "new_moment": new})
    return {"items": items, "note": "시연용 가상 분류"}


def sentences(system: str, user: str, schema) -> dict:
    d = json.loads(user)
    out = []
    tail = {"moments": "연말 장면 메시지의 바탕", "target": "메시지와 접점을 정할 상자 후보", "values": "공감 메시지 재료",
            "touchpoints": "채널 후보 재료"}
    for slot, facts in d["facts"].items():
        resp = [f for f in facts if f["kind"] == "응답"]
        if resp:
            out.append({"slot": slot, "text": f"{resp[0]['text']}. {tail.get(slot, '')}", "evidence": [resp[0]["id"]]})
        ref = [f for f in facts if f["kind"] == "참고 자료"]
        if ref:
            out.append({"slot": slot, "text": ref[0]["text"], "evidence": [ref[0]["id"]]})
    return {"sentences": out}


def review(system: str, user: str, schema) -> dict:
    d = json.loads(user)
    return {"items": [{"index": s["index"], "ok": True, "why": "사실과 맞음(가상 검토)"} for s in d["sentences"]]}


def messages(system: str, user: str, schema) -> dict:
    ids = [rid for rid, _ in _TAG.findall(user)]
    lines = re.findall(r"- (C-[A-Z]+-[A-Z]+) ", user)
    moms = [c for c in lines if c.startswith("C-M-")]
    shares = [c for c in lines if c.startswith("C-S-")]
    out = []
    for i, mo in enumerate(moms[:3]):
        sh = shares[i % len(shares)] if shares else None
        text = f"인스탁스로 {SCENE.get(mo[2:], '연말')} 순간을 찍고 {ACT.get(sh[2:], '바로 나눠요') if sh else '바로 나눠요'}"
        out.append({"text": text, "basis": [mo] + ([sh] if sh else []), "quote_id": ids[i] if i < len(ids) else ""})
    return {"items": out}


def plan_reasons(system: str, user: str, schema) -> dict:
    d = json.loads(user)
    out = []
    for p in d:
        good = [k for k, v in p["evidence"].items() if v == "확인"]
        text = (f"{p['target'].replace('|', ' × ')} 상자에서 {', '.join(good) or '확인 강도 근거 없이'} 근거가 확인 강도. "
                f"{p.get('participation') or ''} 참여와 {', '.join(p['channels'][:2])} 접점이 맞음")
        out.append({"pid": p["pid"], "text": text, "evidence": good})
    return {"items": out}


def question(system: str, user: str, schema) -> dict:
    if "자리: 가치" in user:
        return {"text": "찍으면 바로 나오는 사진이 끌리는 이유를 두 개까지 골라 주세요.", "qtype": "모두 고르기",
                "options": ["찍자마자 볼 수 있음", "사진이 실물로 남음", "모임 분위기가 좋아짐", "선물로 주기 좋음", "꾸미기 재료가 됨",
                            "기타", "해당 없음"], "why": "가장 큰 묶음 장면의 가치를 더 확인(가상 모델)", "evidence": []}
    if "반려" in user:
        return {"text": "연말에 반려동물과 사진을 찍을 계획이 있나요?", "qtype": "객관식",
                "options": ["찍을 계획 있음", "찍을 계획 없음", "반려동물 없음"], "why": "새 묶음 후보 확인", "evidence": ["N-NEW"]}
    if "선물" in user:
        return {"text": "연말에 찍은 사진을 선물에 넣을 생각이 있나요?", "qtype": "객관식",
                "options": ["넣을 생각 있음", "넣을 생각 없음", "모르겠음"], "why": "주관식과 객관식 불일치 확인", "evidence": ["W-MISMATCH"]}
    if "가치" in user:
        return {"text": "찍으면 바로 나오는 사진이 끌리는 이유를 두 개까지 골라 주세요.", "qtype": "모두 고르기",
                "options": ["찍자마자 볼 수 있음", "사진이 실물로 남음", "모임 분위기가 좋아짐", "선물로 주기 좋음", "꾸미기 재료가 됨",
                            "기타", "해당 없음"], "why": "다시 제안(가상 모델)", "evidence": ["REF-VALUE"]}
    return {"text": "연말 사진은 주로 어디에 쓰나요?", "qtype": "모두 고르기",
            "options": ["선물에 넣음", "다이어리에 붙임", "SNS에 올림", "벽에 걸어 둠", "해당 없음"], "why": "쓰임 확인", "evidence": []}


def brands(system: str, user: str, schema) -> dict:
    out = []
    for term, _ in _TAG.findall(user):
        if "캐논" in term:
            out.append({"term": term, "brand": "캐논", "kind": "대체재", "why": "캐논의 즉석 인화 카메라·포토프린터 이름"})
        elif term in ("리코",):
            out.append({"term": term, "brand": "리코", "kind": "브랜드", "why": "카메라 회사 이름"})
        else:
            out.append({"term": term, "brand": "모름", "kind": "모름", "why": "알 수 없음"})
    return {"items": out}


def _idea(name):
    def call(system: str, user: str, schema) -> dict:
        from axagent.study import idea

        return idea.FAKE[name](system, user, schema)
    return call


def inspire(system: str, user: str, schema) -> dict:
    texts = dict(_TAG.findall(user))
    out = []
    for ln in user.split("\n\n")[0].splitlines()[1:]:
        m = re.match(r"- (\S+) · 타깃 (.+?) · 참여 (.+?) · 채널 .* · 고객 답 ID (.*)$", ln)
        if not m:
            continue
        ids = [i.strip() for i in m.group(4).split(",") if i.strip() in texts]
        if ids:
            out.append({"pid": m.group(1), "text": f"{m.group(3)}에서 고객이 말한 장면을 그대로 찍어 보게 해요", "quote_id": ids[0]})
    return {"items": out}


RESPONDERS = {"StudyInspire": inspire, "IdeaParse": _idea("IdeaParse"), "IdeaFeedback": _idea("IdeaFeedback"), "ClusterBatch": cluster, "StudySentences": sentences, "StudyReview": review, "StudyMessages": messages,
              "StudyPlanReasons": plan_reasons, "StudyQuestion": question, "StudyBrandGuesses": brands}
