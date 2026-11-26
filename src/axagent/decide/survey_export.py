"""승인된 설문 내보내기 (11/20). 승인 ①이 끝난 다음 회차 설문을 회사 설문 도구에 올릴 표로 만든다.

칸: 설문 ID, 문항 번호, 문구, 응답 유형, 선택지, 필수 여부, 대상 고객 유형, 출처, 복수 선택, 기타 입력칸
- 복수 선택: 모두 고르기 문항은 '예 (해당 없음은 다른 선택지와 함께 못 고름)'. 설문 도구에서 체크박스로 만든다.
- 기타 입력칸: '기타(직접 작성)' 선택지가 있으면 '예'. 설문 도구에서 기타를 고르면 글 칸이 열리게 만든다.
- 선택지 순서 섞기: 원인 고르기 문항은 '예 (기타, 해당 없음은 맨 끝 고정)'. 설문 도구에서 응답자마다 순서를 섞게 설정한다
  (가설 원인이 늘 맨 앞이면 첫 선택지를 더 고르는 경향 때문에 가설이 저절로 확인되는 순환을 막으려고).
- 선택지 코드표(다음회차_선택지코드.csv, 내부용): 객관식과 모두 고르기 문항의 선택지마다 원인 코드. 다음 회차 응답과 함께
  올리면 고른 선택지를 코드가 바로 원인 코드로 바꾼다(LLM은 '기타'에 쓴 글과 자유 의견만).
- 문항 번호는 응답 표의 문항 ID와 같다(B01, N1, DS03 …). 다음 회차 응답을 그대로 이어 읽으려고 둔다.
- 필수 여부: 척도와 객관식은 '예', 주관식은 '아니오'(응답 부담을 줄이려는 규칙).
- 척도에 선택지가 없으면 1~5로 적는다.
- 개인정보는 넣지 않는다. 받는 사람, 고객 코드, 근거 글은 내보내지 않고, 문구와 선택지는 한 번 더 가림 검사를 한다.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

PERSONAL = "개인 고객"
ACCOUNT_TYPES = ("기업과 제휴처", "키오스크와 사진관")
EXPORT_COLS = ("설문 ID", "문항 번호", "문구", "응답 유형", "선택지", "필수 여부", "대상 고객 유형", "출처", "복수 선택",
               "기타 입력칸", "선택지 순서 섞기")
BANK_COLS = ("설문 ID", "문항 번호", "문구", "응답 유형", "선택지", "원인 코드", "사실 원인 코드")
MULTI = "모두 고르기"
SURVEY_CODES = {"거래처 설문": "B2B", "개인 고객 설문": "B2C", "짧은 설문(휴면 확인)": "DORMANT",
                "짧은 설문(세그먼트 확인)": "SEGMENT", "회복 방법 확인 설문": "KNOWHOW"}
SCALE_DEFAULT = ["1", "2", "3", "4", "5"]
INCLUDED = "포함"
_PHONE = re.compile(r"01[016789][-\s.]?\d{3,4}[-\s.]?\d{4}|\d{2,3}-\d{3,4}-\d{4}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def survey_id(run_id: str, survey: str) -> str:
    return f"SV-{run_id}-{SURVEY_CODES.get(survey, 'ETC')}"


def target_types(survey: str) -> str:
    return "; ".join(ACCOUNT_TYPES) if survey == "거래처 설문" else PERSONAL


def options_of(q: dict) -> list[str]:
    if q.get("options"):
        return list(q["options"])
    return SCALE_DEFAULT if q.get("qtype") == "척도" else []


def required(q: dict) -> bool:
    return q.get("qtype") != "짧은 주관식" and not q.get("optional")


def multi_note(q: dict) -> str:
    if q.get("qtype") != MULTI:
        return "아니오"
    ex = [o for o in q.get("options") or [] if o.startswith("해당 없음")]
    return f"예 ('{ex[0]}'은 다른 선택지와 함께 못 고름)" if ex else "예"


def has_other(q: dict) -> bool:
    return any(o.startswith("기타") for o in q.get("options") or [])


def source_of(q: dict) -> str:
    return " ".join(x for x in (q.get("source") or "", q.get("material") or "") if x)


def scrub(text: str, names: list[str] | None = None) -> tuple[str, list[str]]:
    """전화번호, 이메일, 알고 있는 상호와 대표자 이름을 가린다. 가린 것이 있으면 무엇을 가렸는지 돌려준다."""
    found = []
    for pat, label in ((_PHONE, "[전화번호]"), (_EMAIL, "[이메일]")):
        if pat.search(text or ""):
            found.append(label)
            text = pat.sub(label, text)
    for n in sorted({n for n in names or [] if n and len(n) >= 2}, key=len, reverse=True):
        if n in (text or ""):
            found.append("[이름]")
            text = text.replace(n, "[이름]")
    return text, found


def export_rows(questions: list[dict], run_id: str, names: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """포함된 문항만. (표, 가림 알림)."""
    rows, notes = [], []
    for q in questions:
        if q.get("status") != INCLUDED:
            continue
        text, f1 = scrub(q.get("text") or "", names)
        opts = []
        for o in options_of(q):
            o2, f2 = scrub(o, names)
            opts.append(o2)
            f1 += f2
        if f1:
            notes.append(f"{q['qid']}: {', '.join(f1)} 가림")
        rows.append({"설문 ID": survey_id(run_id, q["survey"]), "문항 번호": q["qid"], "문구": text,
                     "응답 유형": q.get("qtype") or "", "선택지": " / ".join(opts),
                     "필수 여부": "예" if required(q) else "아니오",
                     "대상 고객 유형": "; ".join(q.get("target_types") or []) or target_types(q["survey"]),
                     "출처": source_of(q), "복수 선택": multi_note(q), "기타 입력칸": "예" if has_other(q) else "아니오",
                     "선택지 순서 섞기": "예 (기타, 해당 없음은 맨 끝 고정)" if q.get("shuffle") else "아니오"})
    return rows, notes


def bank_rows(questions: list[dict], run_id: str) -> list[dict]:
    """선택지 코드표. 포함된 객관식과 모두 고르기 문항의 선택지마다 한 줄(원인 코드가 없는 선택지도 적어 고른 선택지로 읽게)."""
    out = []
    for q in questions:
        if q.get("status") != INCLUDED or q.get("qtype") not in ("객관식", MULTI) or not q.get("options"):
            continue
        codes = list(q.get("option_codes") or [])
        codes += [[]] * (len(q["options"]) - len(codes))
        for o, cs in zip(q["options"], codes):
            out.append({"설문 ID": survey_id(run_id, q["survey"]), "문항 번호": q["qid"], "문구": q.get("text") or "",
                        "응답 유형": q["qtype"], "선택지": o, "원인 코드": "+".join(cs),
                        "사실 원인 코드": q.get("fact_code") or ""})
    return out


def to_csv(rows: list[dict], cols: tuple[str, ...] = EXPORT_COLS) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(cols))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def to_xlsx(rows: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "설문"
    ws.append(list(EXPORT_COLS))
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([r[k] for k in EXPORT_COLS])
    for col, width in zip("ABCDEFGHIJK", (26, 10, 60, 12, 40, 10, 30, 20, 30, 12, 28)):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def known_names(get: Any) -> list[str]:
    """가릴 이름: 상호(가명 대응표, 어휘 사전)와 가림기 사전의 사람 이름."""
    out = list((get("pseudonyms") or {}).keys()) + list(((get("vocabulary") or {}).get("businesses") or {}).keys())
    out += list((get("vocabulary") or {}).get("names") or [])
    return out
