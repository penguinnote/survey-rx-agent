"""현장 응답 (11/20). 승인 ①을 거친 설문을 이 컴퓨터의 웹 화면(`axagent respond`)으로 받는다.

응답 경로
- 현장: 담당자가 태블릿으로 거래처를 고르고 같은 질문을 진행한다. 주소에 현장용 열쇠(f)가 있어야 열린다.
- QR: 매장 사장이 QR을 찍어 직접 답한다. 주소의 거래처 열쇠(k)로 누구의 응답인지 정한다.
- 링크: 같은 열쇠를 문자나 메일 링크로 보낸 경우. 개인 고객은 수신 동의 고객에게만 열쇠를 만든다.
주소에는 고객 코드나 이름을 넣지 않는다. 열쇠는 추측할 수 없는 임의 문자열이고, 대응표는 실행 기록(로컬 DB)에만 있다.

저장
- 응답 표(responses)와 같은 칸(고객 코드, 고객 유형, 회차, 문항 ID, 응답, 채널, 응답 시각, 소요 시간)에 응답 경로를 더해
  제출 하나를 산출물 하나(field_response:<번호>)로 남긴다. 내려받기는 입력 응답 파일과 같은 머리글이라 다음 회차에 그대로 읽힌다.
- 채널은 표준 채널로: 현장은 방문, QR과 링크는 링크.
- 답 모양 (11/20 객관식 중심): '기타(직접 작성)'를 고르고 쓴 글은 '기타(직접 작성): 글', 모두 고르기는 고른 선택지를 '; '로 잇는다.
  '해당 없음'은 다른 선택지와 함께 고를 수 없다. 자유 의견은 선택 응답.
"""

from __future__ import annotations

import csv
import io
import secrets
import time
from datetime import datetime
from typing import Any

PERSONAL = "개인 고객"
ACCOUNT_TYPES = ("기업과 제휴처", "키오스크와 사진관")
FIELD, QR, LINK = "현장", "QR", "링크"
ROUTES = (FIELD, QR, LINK)
CHANNEL_OF = {FIELD: "방문", QR: "링크", LINK: "링크"}
B2B_SURVEY, B2C_SURVEY = "거래처 설문", "개인 고객 설문"
INCLUDED = "포함"
PREFIX = "field_response:"
RESP_COLS = {"customer_code": "고객코드", "customer_type": "고객유형", "round": "회차", "channel": "채널",
             "question_id": "문항ID", "answer": "응답", "sent_at": "발송일시", "responded_at": "응답일시",
             "duration_sec": "소요시간", "route": "응답 경로", "option_order": "선택지 순서"}
SCALE = ["1", "2", "3", "4", "5"]
MULTI = "모두 고르기"


def make_access(customers: list[dict], consent: list[dict], *, token: Any = None) -> dict:
    """현장용 열쇠 하나와 고객별 열쇠. 거래처는 모두, 개인 고객은 수신 동의(예)만."""
    tok = token or (lambda: secrets.token_urlsafe(9))
    agreed = {str(r["customer_code"]) for r in consent if r.get("consent") is True}
    keys: dict[str, dict] = {}
    for c in customers:
        code, ctype = str(c.get("customer_code") or ""), c.get("customer_type")
        if not code or (ctype == PERSONAL and code not in agreed) or ctype not in (*ACCOUNT_TYPES, PERSONAL):
            continue
        keys[tok()] = {"code": code, "type": ctype}
    return {"field_key": tok(), "keys": keys, "created_at": time.time()}


def next_round(rounds: list[str]) -> str:
    """다음 회차 이름. 회차가 숫자면 가장 큰 수 + 1."""
    nums = [int(r) for r in rounds if str(r).isdigit()]
    if nums and len(nums) == len(rounds):
        return str(max(nums) + 1)
    return f"{rounds[-1]} 다음" if rounds else "1"


def survey_name(ctype: str | None) -> str:
    return B2C_SURVEY if ctype == PERSONAL else B2B_SURVEY


def questions_for(ctype: str | None, questions: list[dict]) -> list[dict]:
    """그 고객이 받을 문항. 거래처 설문의 원인 문항과 가설 확인 문항은 자기 유형 것만(target_types)."""
    name = survey_name(ctype)
    return [q for q in questions if q.get("survey") == name and q.get("status") == INCLUDED
            and (not q.get("target_types") or ctype in q["target_types"])]


def options_of(q: dict) -> list[str]:
    return list(q.get("options") or []) or (SCALE if q.get("qtype") == "척도" else [])


def required(q: dict) -> bool:
    return q.get("qtype") != "짧은 주관식" and not q.get("optional")


def other_option(q: dict) -> str | None:
    return next((o for o in q.get("options") or [] if o.startswith("기타")), None)


def exclusive(o: str) -> bool:
    return o.strip().startswith("해당 없음")


def compose(q: dict, chosen: list[str], other_text: str = "") -> tuple[str, str]:
    """화면에서 고른 것과 '기타' 칸의 글을 응답 한 칸으로. (답, 문제). 문제가 있으면 답은 빈 문자열.
    - 기타 칸에 글만 쓰고 기타를 안 골랐으면: 모두 고르기나 아무것도 안 고른 경우 기타를 고른 것으로 본다
    - 기타를 골랐는데 글이 없으면 다시 묻는다
    - 모두 고르기에서 '해당 없음'과 다른 선택지를 함께 고르면 다시 묻는다"""
    other = other_option(q)
    text = " ".join((other_text or "").replace(";", ",").split())
    order = {o: i for i, o in enumerate(q.get("options") or [])}
    picked = sorted(dict.fromkeys(c for c in chosen if c), key=lambda c: order.get(c, len(order)))
    if text and other and other not in picked:
        if q.get("qtype") == MULTI or not picked:
            picked.append(other)
        else:
            return "", f"'{other}'를 고르지 않았는데 기타 칸에 글이 있습니다. 기타를 고르거나 글을 지워 주세요"
    if other and other in picked and not text:
        return "", "'기타'를 고르셨다면 내용을 적어 주세요"
    if q.get("qtype") == MULTI:
        ex = [c for c in picked if exclusive(c)]
        if ex and len(picked) > 1:
            return "", f"'{ex[0]}'은 다른 선택지와 함께 고를 수 없습니다"
    return "; ".join(f"{c}: {text}" if c == other else c for c in picked), ""


def missing(questions: list[dict], answers: dict[str, str]) -> list[str]:
    return [q["qid"] for q in questions if required(q) and not str(answers.get(q["qid"]) or "").strip()]


def option_order(run_id: str, code: str, q: dict) -> list[str]:
    """그 응답자에게 보이는 선택지 순서. 원인 고르기 문항(shuffle)은 응답자마다 섞고 기타와 해당 없음은 맨 끝.
    씨앗은 실행, 응답자, 문항이라 같은 사람이 화면을 다시 열어도 같은 순서."""
    from axagent.decide.questionnaire import shuffled

    opts = options_of(q)
    return shuffled(opts, f"{run_id}|{code}|{q['qid']}") if q.get("shuffle") else opts


def build_rows(code: str, ctype: str, rnd: str, questions: list[dict], answers: dict[str, str], route: str,
               started: float, finished: float | None = None, orders: dict[str, list[str]] | None = None) -> list[dict]:
    if route not in ROUTES:
        raise ValueError(f"응답 경로는 {', '.join(ROUTES)} 중 하나: {route}")
    finished = finished or time.time()
    at = datetime.fromtimestamp(finished).isoformat(timespec="seconds")
    dur = round(max(0.0, finished - started), 1)
    rows = []
    for q in questions:
        a = str(answers.get(q["qid"]) or "").strip()
        if not a:
            continue
        order = (orders or {}).get(q["qid"])
        rows.append({"customer_code": code, "customer_type": ctype, "round": rnd, "question_id": q["qid"],
                     "answer": a, "channel": CHANNEL_OF[route], "sent_at": None, "responded_at": at,
                     "duration_sec": dur, "route": route,
                     "option_order": " / ".join(order) if order and q.get("shuffle") else None})
    return rows


def save(store: Any, run_id: str, rows: list[dict], *, by: str) -> str:
    if not rows:
        raise ValueError("저장할 응답이 없습니다")
    key = f"{PREFIX}{int(time.time() * 1000)}-{secrets.token_hex(3)}"
    store.put(run_id, key, {"rows": rows, "by": by, "at": time.time()}, step=f"respond:{rows[0]['route']}")
    store.event(run_id, "respond", "field_response",
                f"{rows[0]['route']} 응답 {rows[0]['customer_code']} 문항 {len(rows)}개 ({by})")
    return key


def all_rows(store: Any, run_id: str) -> list[dict]:
    out = []
    for k in sorted(k for k in store.artifact_keys(run_id) if k.startswith(PREFIX)):
        out += (store.get(run_id, k) or {}).get("rows") or []
    return out


def to_csv(rows: list[dict]) -> str:
    """입력 응답 파일과 같은 머리글(고객코드, 고객유형, 회차, 채널, 문항ID, 응답 …)에 응답 경로를 더한다."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(list(RESP_COLS.values()))
    for r in rows:
        w.writerow(["" if r.get(k) is None else r.get(k) for k in RESP_COLS])
    return buf.getvalue()


def url(base: str, run_id: str, *, key: str | None = None, field_key: str | None = None, route: str = QR) -> str:
    """응답 주소. 고객 코드와 이름은 넣지 않는다."""
    from urllib.parse import urlencode

    q = {"r": run_id}
    if field_key:
        q["f"] = field_key
    else:
        q["k"] = key or ""
        q["via"] = VIA_CODE[route]
    return f"{base.rstrip('/')}/?{urlencode(q)}"


VIA_CODE = {QR: "qr", LINK: "link"}            # 주소에는 영문 짧은 값(QR 크기를 줄이려고)
VIA_ROUTE = {v: k for k, v in VIA_CODE.items()}
