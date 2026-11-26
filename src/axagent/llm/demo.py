"""시연용 가상 LLM. API를 부르지 않고 정해진 규칙으로 답한다.

demo_seed.py가 만든 실행은 config에 llm_provider="fake-demo"를 넣어, 화면에서 승인해 다음 단계가 돌아도
실제 API를 부르지 않게 한다. 원인 코딩은 글에 든 낱말로 코드를 고른다. 매핑은 규칙 제안을 쓴다(llm_mapping=false).
지식 추출은 '조치:'가 든 줄을 사례로, 물음표로 끝나는 번호 줄을 설문 문항으로 본다.
"""

from __future__ import annotations

import re

from axagent.llm.providers import FakeProvider

DEMO = "fake-demo"

# 낱말 → 코드. 시연 데이터에 맞춘 것이라 실제 분류 품질과는 관계없다
_RULES = [
    ("둘 데", "C01"), ("앨범", "C01"), ("찍을 일", "C02"), ("비싸", "C03"), ("값이", "C03"), ("파는 곳", "C04"),
    ("파는 데", "C04"), ("인화 맡기", "C05"), ("어디서 뽑", "C05"), ("고장", "C06"), ("모자라", "C07"), ("모자람", "C07"),
    ("떨어져", "C07"), ("예식", "C08"), ("행사가", "C08"), ("템플릿", "C09"), ("인화지", "C10"), ("재고", "C10"),
    ("멈춰", "C11"), ("수리", "C11"), ("셀프 사진관", "C12"), ("손님이 줄", "C12"), ("큰 사이즈", "C13"),
    ("답이 늦", "C14"), ("홍보물", "C14"), ("남는 게", "C15"), ("반납", "C16"), ("그만", "C16"),
    ("결제", "C99"),
]
_TOPICS = {"결제": "결제 수단 제한"}
_TAG = re.compile(r'<data id="([^"]+)"[^>]*>(.*?)</data>', re.S)


def _code(system: str, user: str, schema) -> dict:
    items = []
    for sid, text in _TAG.findall(user):
        hits = []
        for kw, code in _RULES:
            if kw in text and code not in [h[0] for h in hits]:
                hits.append((code, kw))
        if not hits:
            items.append({"id": sid, "code": "없음", "quote": "", "new_topic": ""})
            continue
        for code, kw in hits[:2]:
            # 낱말이 든 구절(마침표, 쉼표로 나눈 한 토막)을 그대로 인용한다
            quote = next(part.strip() for part in re.split(r"[.,!?]", text) if kw in part)
            items.append({"id": sid, "code": code, "quote": quote, "new_topic": _TOPICS.get(kw, "")})
    return {"items": items, "note": "시연용 가상 분류"}


_DATE = re.compile(r"\d{4}\s*[년.\-/]\s*\d{1,2}\s*[월.\-/]\s*\d{1,2}\s*일?")
_CODE = re.compile(r"\b[SBPK]-\d{3}\b")
_ACT = re.compile(r"^- (A\d+) (.+?) \(원인 ([^)]*)\)$", re.M)
_CTYPES = [("개인", "개인"), ("키오스크", "키오스크"), ("사진관", "사진관"), ("제휴처", "제휴처"), ("예식장", "제휴처")]
_HEAD = re.compile(r"^(\d+\.\s+|■\s*)")


def _extract(system: str, user: str, schema) -> dict:
    """지식 추출 흉내. 인용은 원문 줄에서 글자 그대로 잘라 온다."""
    m = _TAG.search(user)
    text = m.group(2) if m else ""
    acts = [(aid, [c.strip() for c in causes.split(",")]) for aid, _, causes in _ACT.findall(system)]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    cases, questions, context = [], [], []
    for ln in lines:
        if re.match(r"\d+\.\s.+\?", ln):
            questions.append({"text": ln, "qtype": "척도" if "(1~5)" in ln else "주관식", "target_type": "",
                              "quote": ln[:80]})
            continue
        if "조치:" not in ln:
            context.append(ln)
            continue
        heads = [c for c in context if _HEAD.match(c)]
        body = " ".join([c for c in context if not _HEAD.match(c)][-1:] + [ln])
        context = []
        before, after = body.split("조치:", 1)
        codes = []
        for kw, code in _RULES:
            if kw in before and code != "C99" and code not in codes:
                codes.append(code)
        codes = codes[:2]
        act = next((aid for aid, causes in acts if codes and codes[0] in causes), None)
        result = "성공" if "성공" in after else "실패" if "실패" in after else "모름"
        title = _HEAD.sub("", heads[-1]) if heads else before.split(".")[0]
        code = _CODE.search(" ".join(heads[-1:] + [body]))
        summary = f"{code.group(0)} {title.replace(code.group(0), '').strip()}" if code else title
        date = _DATE.search(body)
        cases.append({
            "summary": summary[:60],
            "customer_type": next((t for kw, t in _CTYPES if kw in " ".join(heads[-1:] + [body])), ""),
            "cause_codes": codes, "action_ids": [act] if act else [],
            "new_action": "" if act else after.split("결과:")[0].strip(" ."),
            "result": result, "result_detail": after.split("결과:", 1)[1].strip() if "결과:" in after else "",
            "date_text": date.group(0) if date else "", "quote": ln[ln.index("조치:"):][:80].rstrip()})
    style = [{"kind": "거래처 설문", "text": q["text"], "quote": q["quote"]} for q in questions[:1]]
    return {"cases": cases, "questions": questions, "style_sentences": style, "note": "시연용 가상 추출"}


_RX_TARGET = re.compile(r"^대상 (.+?) \(", re.M)
_RX_ACTION = re.compile(r"^- (A\d+) .*$", re.M)


def _rx(system: str, user: str, schema) -> dict:
    """처방 고르기 흉내. 대상마다 후보 위에서 두 개(둘 다 할인이면 할인 아닌 후보로 바꿈)."""
    picks = []
    heads = list(_RX_TARGET.finditer(user))
    for i, m in enumerate(heads):
        block = user[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(user)]
        lines = [(a.group(1), a.group(0)) for a in _RX_ACTION.finditer(block)]
        if not lines:
            continue
        def disc(ln: str) -> bool:
            return "할인" in [x.strip() for x in ln.split("|")[-1].split(",")]

        ev = re.findall(r'<data id="([^"]+)"', block)
        ids = [lines[0][0]]
        rest = [(aid, ln) for aid, ln in lines[1:] if not (disc(lines[0][1]) and disc(ln))]
        if len(ev) >= 2:            # 두 번째 액션은 첫 액션과 다른 근거가 있을 때만
            ids += [aid for aid, _ in rest[:1]]
        picks.append({"target": m.group(1), "action_ids": ids, "reason": "시연용 가상 선택: 후보 맨 위 액션",
                      "case_ids": [], "evidence_ids": ev[:1], "second_evidence_ids": ev[1:2] if len(ids) == 2 else []})
    return {"picks": picks, "note": "시연용 가상 처방"}


_CARD_CAUSE = re.compile(r"^원인 (.+)$", re.M)
_CARD_ACTION = re.compile(r"^- (A\d+) ([^|]+?) \|", re.M)


def _card(system: str, user: str, schema) -> dict:
    """처방 카드 글 흉내. 원인 이름과 액션 이름으로 명사형 한 줄씩."""
    cards = []
    heads = list(_RX_TARGET.finditer(user))
    for i, m in enumerate(heads):
        block = user[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(user)]
        cause = _CARD_CAUSE.search(block)
        names = [re.sub(r"^C\d+\s*", "", x.strip()) for x in (cause.group(1).split(",") if cause else [])]
        ev = re.findall(r'<data id="[^"]+"[^>]*>([^<]*)</data>', block)
        reason = "원인 코드와 맞는 액션 선택"
        if "검토 반려 사유" in block and ev:      # 반려되면 근거 원문을 인용해 이유를 다시 씀
            reason = f'근거 원문 "{ev[0][:24]}" 기준 판단'
        cards.append({"target": m.group(1),
                      "situation": f"{names[0] if names else '원인'} 관련 응답 확인",
                      "action_lines": [{"action_id": a.group(1),
                                        "text": a.group(2).strip() + ("" if a.group(2).strip().endswith("제안") else " 제안")}
                                       for a in _CARD_ACTION.finditer(block)],
                      "reason": reason})
    return {"cards": cards, "note": "시연용 가상 카드"}


_REVIEW_ACTION = re.compile(r"^- (A\d+) ", re.M)
_Q_TARGET = re.compile(r"^문항 (\S+) \(", re.M)
_MATERIAL = re.compile(r"^재료 (\S+) \(([^,]+), ([^,]+), 대상 ([^)]+)\)\n내용: (.+)$", re.M)


_DAYS = ["3일 이하", "4~7일", "8~14일", "15일 이상"]
_TIMES = ["없음", "1번", "2~3번", "4번 이상"]
_YES = ["예", "아니오", "모르겠음"]
# 시연용 가상 LLM이 쓰는 사실·정도 문항 (원인 코드별). 실제 모델은 이 표를 보지 않는다
_FACTS = {
    "C01": ("최근 3개월 사진을 둘 곳이 없어서 찍지 않은 적이 몇 번 있었나요?", "횟수·기간", _TIMES),
    "C02": ("최근 3개월 사진을 찍은 날은 며칠이었나요?", "횟수·기간", ["없음", "1~2일", "3~5일", "6일 이상"]),
    "C03": ("최근 3개월 가격 때문에 필름을 사지 않은 적이 몇 번 있었나요?", "횟수·기간", _TIMES),
    "C04": ("최근 3개월 필름을 사려다 파는 곳을 못 찾은 적이 몇 번 있었나요?", "횟수·기간", _TIMES),
    "C07": ("최근 3개월 행사 중에 필름이 떨어진 적이 몇 번 있었습니까?", "횟수·기간", _TIMES),
    "C08": ("최근 3개월 동안 행사는 몇 건이었습니까?", "횟수·기간", ["없음", "1~2건", "3~5건", "6건 이상"]),
    "C09": ("최근 3개월 템플릿이 없어 출력을 하지 않은 행사가 몇 번 있었습니까?", "횟수·기간", _TIMES),
    "C10": ("최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?", "횟수·기간", _DAYS),
    "C11": ("최근 3개월 기계가 멈춰 출력을 못 한 날은 며칠이었습니까?", "횟수·기간", ["없음", "1~2일", "3~5일", "6일 이상"]),
    "C12": ("최근 6개월 사이 근처에 새 사진 매장이 생겼습니까?", "그 밖 객관식", _YES),
    "C13": ("최근 3개월 원하는 상품을 뽑지 못해 돌려보낸 손님이 몇 번 있었습니까?", "횟수·기간", _TIMES),
    "C14": ("최근 3개월 본사에 지원을 요청하고 답을 받기까지 며칠 걸렸습니까?", "횟수·기간", _DAYS),
    "C15": ("최근 3개월 단가 때문에 필름 주문을 줄인 적이 몇 번 있었습니까?", "횟수·기간", _TIMES),
}


_TO_B2C = (("있었습니까?", "있었나요?"), ("걸렸습니까?", "걸렸나요?"), ("어떻습니까?", "어떤가요?"),
           ("생겼습니까?", "생겼나요?"), ("이었습니까?", "이었나요?"))


def _tone(text: str, b2b: bool) -> str:
    """거래처는 합쇼체, 개인 고객은 해요체로 끝을 맞춘다."""
    for formal, polite in _TO_B2C:
        text = text.replace(polite, formal) if b2b else text.replace(formal, polite)
    return text


def _qdraft(system: str, user: str, schema) -> dict:
    """가설 문항 흉내 (11/20 셋째). 원인 문항은 코드가 만들므로 재료(가장 위 가설)마다 사실·정도 문항.
    '이 문항이 확인할 원인'의 첫 코드로 문항을 고르고, 없으면 횟수 문항. 거래처는 합쇼체, 개인 고객은 해요체."""
    drafts = []
    for m in _MATERIAL.finditer(user):
        mid, survey, body = m.group(1), m.group(3), m.group(5)
        block = user[m.end(): user.find("\n재료 ", m.end()) if "\n재료 " in user[m.end():] else len(user)]
        want = re.search(r"이 문항이 확인할 원인: (C\d\d)", block)
        code = re.search(r"\b(C\d\d)\s+([^,:()]+)", body)
        name = code.group(2).strip()[:12] if code else "이 문제"
        b2b = survey.startswith("거래처")
        codes = [want.group(1)] if want else ([code.group(1)] if code else [])
        fact = _FACTS.get(codes[0]) if codes else None
        if fact:
            text, form, opts = fact
            text = _tone(text, b2b)
            first = {"text": text, "qtype": "객관식", "form": form, "options": opts,
                     "option_codes": [[] for _ in opts], "cause_codes": codes}
            drafts.append({"material_id": mid, "candidates": [first, first]})
            continue
        count = {"text": f"한 달 동안 {name} 문제가 몇 번 있었습니까?" if b2b
                 else f"한 달 동안 {name} 문제가 몇 번 있었나요?",
                 "qtype": "객관식", "form": "횟수·기간", "options": ["없음", "1번", "2~3번", "4번 이상"],
                 "option_codes": [[], [], [], []], "cause_codes": codes}
        plain = {"text": "최근 3개월 주문은 그 전 3개월과 비교해 어떻습니까?" if b2b
                 else "최근 3개월 사진을 찍은 날은 그 전 3개월과 비교해 어떤가요?",
                 "qtype": "객관식", "form": "그 밖 객관식", "options": ["줄었음", "비슷함", "늘었음", "모르겠음"],
                 "option_codes": [[], [], [], []], "cause_codes": codes}
        drafts.append({"material_id": mid, "candidates": [count, plain]})
    return {"drafts": drafts, "note": "시연용 가상 문항"}


def _hyp(system: str, user: str, schema) -> dict:
    ids = re.findall(r"^- (\S+?):", user, re.M)
    return {"picks": [{"candidate_id": i, "reason": "시연용 가상 선택"} for i in ids[:3]], "note": ""}


def _review(system: str, user: str, schema) -> dict:
    """검토 흉내. 첫 검토에서 맨 앞 카드 하나만 반려한다(액션이 둘이면 두 번째 액션, 하나면 판단 이유). 다시 검토는 모두 통과."""
    reviews = []
    if "\n대상 " not in "\n" + user:            # 설문 문항 검수: 모두 통과
        return {"reviews": [{"target": m.group(1), "verdict": "통과", "issues": []}
                            for m in _Q_TARGET.finditer(user)], "note": "시연용 가상 검수"}
    heads = list(_RX_TARGET.finditer(user))
    blocks = [user[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(user)] for i, m in enumerate(heads)]
    # 반려할 카드 하나: 한도 보류가 없고 액션이 둘인 카드, 없으면 맨 앞 카드 (한도 보류 장면은 그대로 남게)
    pick = next((i for i, b in enumerate(blocks) if "한도 초과" not in b
                 and len(_REVIEW_ACTION.findall(b.split("근거 원문")[0])) >= 2), 0)
    for i, m in enumerate(heads):
        block = blocks[i]
        verdict, issues = "통과", []
        if i == pick and not user.startswith("다시 검토"):
            card = re.search(r'<data id="card-[^"]*"[^>]*>(.*?)</data>', block, re.S)
            lines = card.group(1).splitlines() if card else []
            acts = [a.group(1) for a in _REVIEW_ACTION.finditer(block.split("근거 원문")[0])]
            ev = [x for x in re.findall(r'<data id="([^"]+)"', block) if not x.startswith("card-")]
            bullets = [ln[2:].split(" [")[0] for ln in lines if ln.startswith("- ")]
            verdict = "반려"
            if len(acts) >= 2 and len(bullets) >= 2:
                issues = [{"kind": "근거와 액션 불일치", "action_id": acts[1], "sentence": bullets[1],
                           "evidence_ids": ev[:1], "note": "시연용 가상 검토: 근거가 말하는 문제와 다른 액션"}]
            elif len(lines) >= 2:
                issues = [{"kind": "이유와 근거 불일치", "action_id": "", "sentence": lines[-2],
                           "evidence_ids": ev[:1], "note": "시연용 가상 검토: 이유가 근거 원문에서 나오지 않음"}]
        reviews.append({"target": m.group(1), "verdict": verdict, "issues": issues})
    return {"reviews": reviews, "note": "시연용 가상 검토"}


_NOTICE_FILL = {"미션 주제": "가족 나들이", "추천 상품": "큰 사이즈 사진 출력", "행사 유형": "예식",
                "주요 보관 유형": "앨범", "보관 유형": "앨범"}


def _notice(system: str, user: str, schema) -> dict:
    """안내문 빈칸 흉내. 대화 요약은 첫 근거 글의 앞부분(숫자 뺌), 나머지는 정해진 낱말."""
    items = []
    for block in re.split(r"^## 단위 ", user, flags=re.M)[1:]:
        uid = block.splitlines()[0].strip()
        want = re.findall(r"^- ([^:\n]+):", block.split("채울 칸:")[-1].split("근거 글:")[0], re.M)
        ev = _TAG.findall(block)
        slots = []
        for n in want:
            if n == "대화 요약":
                txt = re.sub(r"[\d\-]+", "", ev[0][1]).strip()[:30] if ev else ""
            else:
                txt = _NOTICE_FILL.get(n, "")
            slots.append({"name": n, "text": txt})
        items.append({"unit_id": uid, "slots": slots})
    return {"items": items, "note": "시연용 가상 안내문 빈칸"}


_IV_Q = ["그 일은 언제부터 그랬나요?", "구체적으로 어떤 장면에서 불편하셨나요?", "손님이나 주문에는 어떤 변화가 있었나요?",
         "인화지나 기기 쪽에서 불편한 점은 없었나요?", "가장 먼저 바뀌었으면 하는 점은 무엇인가요?"]


def _interview(system: str, user: str, schema) -> dict:
    """인터뷰어 흉내. 사장 답에서 낱말로 원인을 찾으면 끝내고, 못 찾으면 정해 둔 좁히는 질문을 차례로 쓴다."""
    answers = [t for i, t in _TAG.findall(user) if i.startswith("답")]
    m = re.search(r"지금까지 질문 (\d+)개", user)
    n = int(m.group(1)) if m else 0
    if not answers:
        return {"action": "질문", "question": "안녕하세요. 인스탁스 사업자분들 이야기를 듣고 있어요. 요즘 매장 운영하시면서 "
                "가장 신경 쓰이는 점이 무엇인가요?", "cause_codes": [], "quotes": [], "confirmed": False, "confirm_question": "", "note": "시연용"}
    allowed = set(re.findall(r"^- (C\d+) ", system, re.M))          # 시스템 지시의 코드북(그 유형에 쓰는 코드)만
    for text in reversed(answers):
        for kw, code in _RULES:
            if kw in text and (not allowed or code in allowed):
                q = next((part.strip() for part in re.split(r"[.,!?]", text) if kw in part), text)
                return {"action": "끝", "question": "", "cause_codes": [code], "quotes": [q], "confirmed": True,
                        "confirm_question": "그 일은 보통 한 달에 몇 번쯤 있었나요?", "note": "시연용"}
    return {"action": "질문", "question": _IV_Q[min(max(n - 1, 0), len(_IV_Q) - 1)], "cause_codes": [], "quotes": [],
            "confirmed": False, "note": "시연용"}


def _knowhow(system: str, user: str, schema) -> dict:
    """36부 고객 노하우 자유응답 읽기 흉내: 회복 방법 코드표의 예시 낱말로 코드, 그 낱말이 든 구절을 그대로 인용."""
    from axagent.cases.knowhow import methods, rule_code

    book = methods()
    items = []
    for sid, text in _TAG.findall(user):
        code, quote = rule_code(text, book)
        items.append({"id": sid, "code": code, "quote": quote})
    return {"items": items, "note": "시연용 가상 분류"}


def demo_provider() -> FakeProvider:
    p = FakeProvider(model="fake-demo", responders={"CodedBatch": _code, "ExtractChunk": _extract, "RxBatch": _rx,
                                                    "CardBatch": _card, "ReviewBatch": _review,
                                                    "QDraftBatch": _qdraft, "HypPickBatch": _hyp,
                                                    "NoticeBatch": _notice, "InterviewStep": _interview,
                                                    "KnowhowBatch": _knowhow})
    from axagent.study.fake import RESPONDERS        # 본선 조사 모드(지시문 C) 스키마

    for k, v in RESPONDERS.items():
        p.register(k, v)
    p.name = DEMO
    return p
