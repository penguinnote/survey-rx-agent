"""시장 사례 (8부 방안 1, 11/22 17부 품질 보강). 다른 회사가 같은 위기를 어떻게 넘겼는지 찾아, 영업 담당이 이번 주에 할 행동
한 줄과 근거 사례 2~3줄로 낸다.

흐름(원인 묶음마다): 상황 정리(사실만) → 위기 유형과 검색어(한국어 먼저) → 검색어 검사(거래처 정보가 섞이면 버림) → web_search와
공개 학술 API(OpenAlex, 키 없이, DOI 있는 것만) → 출처마다 실제 글 모으기(검색 정리에서 그 출처를 인용한 문장 + 열어 본 페이지
본문 일부 + 논문 초록) → 사례 뽑기와 출처 종류(실제 글만 보고) → 인용 검사(회사 이름과 한 일이 출처 글에 그대로 있는지, 코드)
→ 관련도(검토 모델, 근거 문장을 함께 내고 코드가 출처 글에 있는지 확인, 2점 이하 버림) → 근거 줄 고르기(최근·한국 우선, 1~2등급
출처 1건 이상) → 한 줄(행동 하나, 쉬운 말, 명사 쌓기 금지는 코드 검사 후 다시 쓰기) → 검토(검토 모델) → 저장.

출처 규칙: 링크는 url_citation 주석, web_search_call.action.sources, 학술 API 결과로 받은 주소만 쓴다. 모델이 본문에 쓴 주소는
쓰지 않는다(sources_from가 본문을 읽지 않는다). 가상 모델 경로에서는 조사하지 않는다(가짜 링크를 만들지 않음).

출처 등급(17부): 1등급 뉴스, 논문, 공식 보고서(연차보고서·공시·정부 자료), 학교 사례 연구. 2등급 블로그, SNS, 영상.
3등급 업체 홍보 글(자기 제품을 써서 고객이 좋아졌다는 글)과 종류를 알 수 없는 글. 한 줄은 근거 줄에 1~2등급 출처가 1건 이상일 때만 보인다.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from pydantic import BaseModel

from axagent.cases import links as lk
from axagent.decide.evidence import drop_evidence_ids

VIRTUAL = "가상 모드라 시장 사례 조사를 하지 않음"
OFF = "이 실행은 시장 사례를 찾지 않음(실행 설정)"
FAILED, WEAK, FOUND = "조사 실패", "근거 부족", "있음"
OLD = "오래된 사례"
PROMO = "업체 홍보 글"
NEWS, PAPER, REPORT, SCHOOL, BLOG, SNS, VIDEO, OTHER_KIND = (
    "뉴스", "논문", "공식 보고서", "학교 사례 연구", "블로그", "SNS", "영상", "기타")
KINDS = (NEWS, PAPER, REPORT, SCHOOL, BLOG, SNS, VIDEO, PROMO, OTHER_KIND)
GRADE = {NEWS: 1, PAPER: 1, REPORT: 1, SCHOOL: 1, BLOG: 2, SNS: 2, VIDEO: 2, PROMO: 3, OTHER_KIND: 3,
         "블로그·SNS": 2}                       # '블로그·SNS'는 8부 결과를 읽을 때만
TEXT_CAP = 1800                                 # 출처 하나의 실제 글(모델에 넣는 길이 상한)
MAX_FETCH = 16                                  # 본문을 열어 보는 출처 수 상한
EXAMPLE_LINE = "행사 일주일 전에 하객 수를 묻고 필름을 미리 보내 두기"   # 지시문의 형태 예시(그대로 쓰면 다시 쓰게 함)
# 명사를 쌓은 표현. 한 줄은 영업 담당이 이번 주에 할 행동이라 이런 말을 쓰지 않는다(코드 검사, 걸리면 다시 쓰게 함)
NOUNY = ("체계화", "방안", "다각화", "고도화", "최적화", "리스크 완화", "기반", "구축", "제고", "극대화", "효율화", "활성화",
         "내재화", "선제적", "전략적", "시너지", "프로세스", "솔루션", "역량 강화", "관리 강화", "대응 강화")
LINE_MIN, LINE_MAX = 20, 55
PROMO_ONLY = "업체 홍보 글만 있어 한 줄을 만들지 않음"
MAX_SEARCH_CALLS, CAUSE_COST_CAP = 6, 0.25      # 원인 하나당 web_search 호출 상한, 비용 상한(달러). 설정값 표가 우선(17부 후속)
# 원인 하나 안에서 다음 호출 전에 남겨 둘 최대 예상 비용(17부 실측: 검색 한 번 0.01~0.07, 뽑기 0.02, 관련도·검토는 gpt-5)
RESERVE = {"cases_plan": 0.01, "cases_search": 0.03, "cases_extract": 0.03, "cases_relevance": 0.06, "cases_line": 0.01,
           "cases_review": 0.04}


class CrisisType(BaseModel):
    name: str
    description: str


class SearchPlan(BaseModel):
    crisis_types: list[CrisisType]      # 업종과 무관한 위기 유형 1~2개
    queries_ko: list[str]               # 2~3개(먼저 씀, 한국어 뉴스 기사가 나오게)
    queries_en: list[str]               # 2~3개(뉴스·공식 보고서가 나오게)
    queries_academic: list[str]         # 1~2개, 공개 학술 API(OpenAlex)에 보낼 영어 학술 검색어(예: supply chain recovery)


class SourceNote(BaseModel):
    source_id: str
    kind: str                           # 뉴스 | 논문 | 공식 보고서 | 학교 사례 연구 | 블로그 | SNS | 영상 | 업체 홍보 글 | 기타
    publisher: str                      # 매체·기관·회사 이름(글에 있으면), 모르면 빈 글
    korean: bool                        # 한국 매체이거나 한국 회사 이야기
    year: str                           # 글 날짜 YYYY, 모르면 빈 글


class CaseItem(BaseModel):
    source_id: str
    company: str                        # 출처 글에 적힌 이름 그대로
    industry: str
    year: str                           # 그 일을 한 해 YYYY, 모르면 빈 글
    crisis: str
    action: str                         # 한 일(짧게)
    action_quote: str                   # 한 일이 적힌 출처 글 문장 그대로
    result: str                         # 결과(글에 적힌 것만)


class CaseList(BaseModel):
    cases: list[CaseItem]
    sources: list[SourceNote]


class RelevanceItem(BaseModel):
    case_no: int
    target_check: str                   # 19부: 사례의 제품이나 고객이 우리 원인과 같은 대상인지 한 줄(예: '농업용 비닐 필름이라 사진 필름과 다름')
    same_target: bool                   # 같은 대상이면 true. 낱말만 같고 다른 대상이면 false(점수는 0)
    score: int                          # 1~5
    reason: str
    quote: str                          # 점수의 근거가 되는 출처 글 문장 그대로


class RelevanceList(BaseModel):
    items: list[RelevanceItem]


class OneLine(BaseModel):
    line: str                           # 40자 안팎, 행동 하나
    source_ids: list[str]


class CaseReview(BaseModel):
    verdict: str                        # 통과 | 반려
    reason: str


PLAN_SYS = ("너는 B2B 영업 전략 조사원이다. 아래 사실만 보고, 업종과 무관하게 같은 성격의 위기 유형 1~2개를 정하고, 다른 회사가 "
            "그 위기를 넘긴 사례를 찾을 검색어를 만든다. 사례는 뉴스, 공식 보고서(연차보고서·공시·정부 자료), 논문에서 나와야 한다.\n"
            "- queries_ko 2~3개: 한국어 뉴스 기사를 찾는 검색어. 한국 기업과 한국 언론 기사가 나오게 '기사', '보도' 같은 말과 위기를 넘긴 "
            "방법과 결과('해결', '회복', '줄였다', '되찾았다')를 넣는다\n"
            "- queries_en 2~3개: 영어 뉴스나 공식 보고서를 찾는 검색어('how … recovered', 'reduced', 'annual report' 같은 말)\n"
            "- queries_academic 1~2개: 학술 논문 검색용 짧은 영어 주제어(예: 'supply chain disruption recovery', "
            "'demand decline response B2B'). 회사 이름은 넣지 않는다\n"
            "업체가 자기 제품을 홍보하는 고객 사례 글이 나오는 말('솔루션', 'case study', 'customer story')은 넣지 않는다. 최근 10년 사례가 "
            "나오게 하고, 같은 고객 관계(입력의 '고객 관계')에서 겪은 사례를 찾는 말을 넣는다. 검색어에 회사 이름, 사람 이름, 거래처 코드, "
            "고객 응답 문장을 넣지 않는다. 우리 회사 이름도 넣지 않는다.")
SEARCH_SYS = ("검색 결과에서 이 위기를 넘긴 회사 사례만 정리한다: 회사가 한 일과 그 뒤 좋아진 결과(회복, 결품 감소, 매출이나 거래처를 "
              "되찾음 등)가 글에 함께 적힌 것. 위기만 있고 벗어난 내용이 없는 글은 쓰지 않는다. 뉴스 기사, 공식 보고서(연차보고서·공시·"
              "정부 자료), 논문, 학교 사례 연구만 쓴다. 업체가 자기 제품이나 서비스를 쓴 고객이 좋아졌다고 홍보하는 글은 쓰지 않는다. "
              "사례마다 회사 이름, 연도, 한 일, 결과를 한 문장에 쓰고 출처 인용을 단다. 최근 10년 사례를 먼저 쓴다. 확인된 사실만 쓰고 추측하거나 "
              "주소를 본문에 직접 쓰지 않는다.")
EXTRACT_SYS = ("아래 출처마다 붙은 실제 글(검색 정리에서 그 출처를 인용한 문장, 열어 본 페이지 본문 일부, 논문 초록)만 보고 회사 사례를 "
               "뽑는다. 출처 글에 없는 사례, 회사 이름이 없는 사례는 쓰지 않는다. 사례마다 출처 ID(S숫자)를 하나 붙인다. "
               "company는 출처 글에 적힌 이름을 글자 그대로, action_quote는 그 회사가 한 일이 적힌 출처 글의 문장을 글자 그대로 "
               "옮긴다(바꾸거나 줄이지 않는다). action과 result는 짧게 쓰되 글에 적힌 것만 쓴다. result는 그 일 뒤 위기에서 벗어난 결과"
               "(회복, 감소, 되찾음 등)이고, 글에 없으면 빈 글. "
               "year는 그 일을 한 해(YYYY), 모르면 빈 글.\n"
               "sources에는 출처마다 종류를 하나 고른다: 뉴스, 논문, 공식 보고서(연차보고서·공시·정부 자료), 학교 사례 연구, "
               "블로그, SNS, 영상, 업체 홍보 글(그 업체가 자기 제품이나 서비스를 써서 고객이 좋아졌다고 쓴 글), 기타. "
               "publisher는 매체·기관·회사 이름, korean은 한국 매체이거나 한국 회사 이야기면 true, year는 글 날짜(YYYY).")
RELEVANCE_SYS = ("검토자다. 사례가 우리 묶음의 위기와 얼마나 맞는지 아래 기준으로 1~5점을 매긴다.\n"
                 "- 5점: 같은 위기(원인)를 같은 고객 관계(입력의 '고객 관계', 예: B2B 공급, 대리점, 행사)에서 겪고 벗어난 사례\n"
                 "- 4점: 같은 위기를 다른 고객 관계에서 겪고 벗어난 사례\n"
                 "- 3점: 비슷한 위기(구조가 같은 위기)를 겪고 벗어난 사례\n"
                 "- 2점 이하: 위기가 다르거나, 벗어났다는 내용이 없거나, 회사가 자기 제품을 홍보하는 내용뿐\n"
                 "- 0점: 같은 낱말이 다른 대상을 가리키는 사례(예: 우리는 즉석 사진 필름인데 사례는 농업용 비닐 필름, 우리는 사진관인데 "
                 "사례는 영화관). 먼저 target_check에 사례의 제품이나 고객이 우리 제품·고객과 같은 대상인지 한 줄로 쓰고, 다른 대상이면 "
                 "same_target=false, score=0으로 한다. 업종이 달라도 같은 성격의 위기(공급 지연, 수요 감소 등)를 다룬 사례는 다른 대상이 아니다.\n"
                 "점수마다 근거가 되는 문장을 그 사례의 출처 글에서 글자 그대로 옮겨 quote에 넣는다(바꾸지 않는다). "
                 "목록의 모든 사례에 하나씩 낸다(case_no는 목록 번호 그대로).")
LINE_SYS = ("아래 근거 사례만 써서, 우리 묶음 거래처를 챙기려고 영업 담당이 이번 주에 할 수 있는 행동 하나를 쉬운 말로 40자 안팎 "
            "한 줄로 쓴다. 무엇을 언제 하는지 보이게 쓰고 동사의 '-기' 꼴로 끝낸다(예: '묻기', '보내 두기', '정하기'). '영업 담당이', "
            "'이번 주에' 같은 말로 시작하지 않는다. 지시문의 예시 문장을 그대로 쓰지 않고, 말줄임표(…)를 쓰지 않는다. "
            "명사를 쌓은 말(체계화, 방안, 다각화, 고도화, 최적화, 리스크 완화, 기반, 구축, 제고 같은 말)과 '및'을 쓰지 않는다. "
            "특정 업체에 연락하라는 말은 쓰지 않는다. 행동은 하나만. 사례에 없는 숫자나 약속(할인, 보상, 무료)을 쓰지 않는다. "
            "source_ids에는 근거 사례의 출처 ID를 쓴다.")
REVIEW_SYS = ("검토자다. 한 줄 추천이 영업 담당이 이번 주에 할 행동 하나인지, 연결된 근거 사례로 뒷받침되는지, 과장이나 사례에 없는 "
              "주장이 있는지 본다. 그렇다면 verdict='통과', 아니면 '반려'와 이유.")

# 19부: 우리 회사와 제품(사례가 같은 대상인지 보는 기준, '자사' 꼬리표). 업종 꼬리표는 저장된 사례에도 코드가 회사 이름과 업종 글로 붙인다
OUR_PRODUCT = "즉석 사진 필름·인화지·사진 출력 기기(후지필름 인스탁스)를 사진관·키오스크 운영자, 예식장·호텔·기업 행사, 개인 고객에게 공급"
SELF_NAMES = ("후지필름", "fujifilm", "fuji film", "富士フイルム", "인스탁스", "instax")
SAME_INDUSTRY_WORDS = ("사진", "영상", "인쇄", "이미징", "카메라", "인화", "출판", "photo", "imaging", "print", "camera",
                       "video", "film", "publishing")
SELF, SAME_INDUSTRY, OTHER_INDUSTRY = "자사", "같은 업종", "다른 업종"


def industry_tag(company: str, industry: str) -> str:
    """사례 회사가 우리(자사)인지, 같은 업종(사진·영상·인쇄)인지, 다른 업종인지. 회사 이름과 업종 글만 본다."""
    c, ind = (company or "").lower(), (industry or "").lower()
    if any(n in c for n in SELF_NAMES):
        return SELF
    if any(w in ind for w in SAME_INDUSTRY_WORDS) and not any(w in ind for w in ("농업", "농업용", "agricultur", "포장재")):
        return SAME_INDUSTRY
    return OTHER_INDUSTRY


def plain_reason(m: dict) -> str:
    """19부: 한 줄을 만들지 않은 이유를 영업 담당이 읽을 쉬운 한 줄로. 내부 표현(검색 호출 상한, 관련도 점수)은 조사 기록에만."""
    notes = " ".join(m.get("notes") or [])
    n = len(m.get("evidence") or [])
    if m.get("promo_only"):
        return PROMO_ONLY
    if "쓸 수 있는 검색어가 없음" in notes:
        return "거래처 정보 없이 쓸 검색어를 만들지 못해 사례를 찾지 않음"
    if "비용 상한" in notes and not n:
        return "조사 비용 상한에 닿아 사례를 다 찾지 못함"
    if "모두 3등급" in notes:
        return "믿을 만한 출처(뉴스·보고서·논문)의 사례가 없어 한 줄을 만들지 않음"
    if "형식 검사" in notes:
        return "관련 사례는 있지만 한 줄이 쉬운 행동 문장으로 정리되지 않아 보이지 않음"
    if "검토 반려" in notes:
        return "관련 사례는 있지만 한 줄이 검토에서 반려되어 보이지 않음"
    if n == 0:
        return "관련 있는 사례를 찾지 못해 한 줄을 만들지 않음"
    if n < 2:
        return f"관련 있는 사례가 {n}건뿐이라 한 줄을 만들지 않음"
    return "근거가 모자라 한 줄을 만들지 않음"


# 고객 유형 → 고객 관계(사례 조사의 같은 관계 판단). 설정에 없는 유형은 'OO 거래처 공급(B2B)'
RELATION = {"키오스크와 사진관": "매장·대리점 공급(B2B: 사진관과 키오스크 운영자에게 소모품과 기기를 공급)",
            "기업과 제휴처": "행사·제휴처 공급(B2B: 예식장, 호텔, 기업 행사에 필름과 출력을 공급)",
            "개인 고객": "개인 소비자 판매(B2C)"}


# --------------------------------------------------------------------------- 상황과 검색어 검사


def relation(types: list[str]) -> str:
    return " / ".join(RELATION.get(t, f"{t} 거래처 공급(B2B)") for t in types if t)


def situation(group: dict, *, codebook: dict[str, str] | None = None) -> dict:
    """AI에 넘기는 묶음 사실. 거래처 이름, 코드, 가명, 금액, 응답 원문은 넣지 않는다."""
    types = list(group.get("types") or {}) or [group.get("customer_type") or ""]
    types = [t for t in types if t]
    return {"고객 유형": ", ".join(types) or group.get("region") or "",
            "고객 관계": relation(types),
            "주요 원인": group.get("cause_name") or "",
            "매출 변화율": None if group.get("sales_change") is None else f"{group['sales_change'] * 100:+.0f}%",
            "주문 빈도 변화": None if group.get("freq_change") is None else f"{group['freq_change'] * 100:+.0f}%",
            "기간": group.get("months") or ""}


def situation_text(s: dict) -> str:
    return "\n".join(f"- {k}: {v}" for k, v in s.items() if v not in (None, ""))


def banned_terms(*, codes: list[str], names: list[str], pseudonyms: list[str]) -> list[str]:
    return sorted({t.strip() for t in [*codes, *names, *pseudonyms] if t and len(t.strip()) >= 2})


def check_queries(queries: list[str], banned: list[str], responses: list[str], n: int = 8) -> tuple[list[str], list[dict]]:
    """거래처 이름, 코드, 가명이 들어 있거나 응답 원문 n글자 이상이 그대로 들어 있는 검색어는 버린다."""
    joined = "\n".join(re.sub(r"\s+", "", r) for r in responses or [] if r)
    kept, dropped = [], []
    for q in queries:
        q0 = (q or "").strip()
        if not q0:
            continue
        hit = next((b for b in banned if b and b.lower() in q0.lower()), None)
        why = f"거래처 정보 '{hit}'" if hit else ""
        if not why and joined:
            flat = re.sub(r"\s+", "", q0)
            for i in range(0, max(0, len(flat) - n + 1)):
                if flat[i:i + n] in joined:
                    why = f"응답 원문 일부 '{flat[i:i + n]}'"
                    break
        if why:
            dropped.append({"query": "(가림)", "why": why})
        else:
            kept.append(q0)
    return kept, dropped


# --------------------------------------------------------------------------- 출처와 종류


def _norm_url(u: str) -> str:
    p = urllib.parse.urlsplit(u.strip())
    q = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.startswith("utm_")])
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", q, ""))


NEWS_HOSTS = ("hankyung.com", "yna.co.kr", "chosun.com", "joongang.co.kr", "donga.com", "mk.co.kr", "hani.co.kr", "khan.co.kr",
              "sedaily.com", "edaily.co.kr", "mt.co.kr", "asiae.co.kr", "koreatimes.co.kr", "koreaherald.com", "v.daum.net",
              "n.news.naver.com", "news.naver.com", "ohmynews.com", "newsis.com", "news1.kr", "etnews.com", "zdnet.co.kr",
              "bloter.net", "fnnews.com", "heraldcorp.com", "seoul.co.kr", "segye.com", "kmib.co.kr", "hankookilbo.com",
              "nocutnews.co.kr", "inews24.com", "dt.co.kr", "ebn.co.kr", "thebell.co.kr", "businesspost.co.kr", "biz.chosun.com",
              "economist.co.kr", "joseilbo.com", "kbs.co.kr", "mbc.co.kr", "sbs.co.kr", "ytn.co.kr", "jtbc.co.kr", "kyongbuk.co.kr",
              "japantimes.co.jp", "nikkei.com", "asia.nikkei.com", "reuters.com", "bloomberg.com", "nytimes.com", "wsj.com",
              "ft.com", "cnbc.com", "bbc.", "theguardian.com", "forbes.com", "businessinsider.com", "ajc.com", "digitimes.com",
              "abcnews.com", "apnews.com", "economist.com", "fortune.com", "time.com", "washingtonpost.com", "latimes.com",
              "supplychaindive.com", "retaildive.com", "fooddive.com", "modernretail.co", "techcrunch.com", "theverge.com",
              "logisticsmgmt.com", "freightwaves.com", "industryweek.com", "fastcompany.com", "inc.com", "wired.com")
ACADEMIC_HOSTS = ("doi.org", "arxiv.org", "sciencedirect", "springer", "jstor", "dbpia", "kci.go.kr", "scholar.", "researchgate",
                  "tandfonline", "wiley.com", "mdpi.com", "emerald.com", "sagepub", "ssrn.com", "riss.kr", "scienceon.kisti",
                  "ieeexplore", "acm.org", "nature.com", "semanticscholar", "openalex", "pubmed", "ncbi.nlm.nih.gov")
SCHOOL_HOSTS = ("hbs.edu", "hbr.org", "hbsp.harvard.edu", "gsb.stanford.edu", "sloanreview.mit.edu", "knowledge.wharton",
                "insead.edu", "kellogg.northwestern", "ivey.uwo", "ivypub", "thecasecentre.org", "casecentre", "kaist.ac.kr",
                "snu.ac.kr", "yonsei.ac.kr", "korea.ac.kr")
REPORT_HOSTS = ("dart.fss.or.kr", "kind.krx.co.kr", "sec.gov", "annualreports.com", "investor.", "ir.", "kotra.or.kr",
                "kosis.kr", "kdi.re.kr", "kiet.re.kr", "oecd.org", "worldbank.org", "mckinsey.com", "bcg.com", "deloitte.com",
                "pwc.com", "kpmg.com", "ey.com", "bain.com", "accenture.com", "europa.eu", "who.int", "imf.org")
VIDEO_HOSTS = ("youtube.com", "youtu.be", "vimeo.com", "tv.naver.com", "tv.kakao.com")
SNS_HOSTS = ("instagram.com", "x.com", "twitter.com", "facebook.com", "linkedin.com", "threads.net", "tiktok.com")
BLOG_HOSTS = ("blog.naver.com", "m.blog.naver.com", "tistory.com", "brunch.co.kr", "medium.com", "velog.io", "wordpress.com",
              "blogspot.com", "substack.com", "post.naver.com", "cafe.naver.com", "dev.to", "notion.site")
PROMO_PATH = re.compile(r"/(customers?|case-stud(y|ies)|success-stor(y|ies)|customer-stor(y|ies)|clients?|testimonials?|"
                        r"references?|use-cases?|resources/case|casestud)", re.I)


def _host_in(host: str, hosts: tuple[str, ...]) -> bool:
    return any(h in host for h in hosts)


def kind_of(url: str, guess: str = "") -> str:
    """주소로 정할 수 있는 종류. 주소로 안 되면 모델이 글을 보고 고른 종류(guess), 그것도 없으면 '기타'."""
    p = urllib.parse.urlsplit(url)
    host, path = p.netloc.lower(), p.path
    if _host_in(host, VIDEO_HOSTS):
        return VIDEO
    if _host_in(host, ACADEMIC_HOSTS):
        return PAPER
    if _host_in(host, SCHOOL_HOSTS) or (host.endswith((".edu", ".ac.kr", ".ac.uk", ".edu.au")) and "case" in path.lower()):
        return SCHOOL
    if _host_in(host, SNS_HOSTS):
        return SNS
    if _host_in(host, BLOG_HOSTS) or host.startswith("blog."):
        return BLOG
    if _host_in(host, NEWS_HOSTS) or host.startswith("news.") or "/news/" in path or "/article" in path.lower():
        return NEWS
    if _host_in(host, REPORT_HOSTS) or host.endswith((".go.kr", ".gov", ".gov.uk", ".or.kr", ".re.kr")) \
            or re.search(r"annual[-_ ]?report|sustainability|사업보고서|연차보고서|ir/|/ir\b", url, re.I):
        return REPORT
    if host.endswith((".edu", ".ac.kr", ".ac.uk")):
        return SCHOOL
    g = {"블로그·SNS": BLOG}.get(guess, guess)
    if g in KINDS:
        return g
    if PROMO_PATH.search(path):
        return PROMO
    return OTHER_KIND


def final_kind(url: str, model_kind: str = "") -> str:
    """주소 규칙과 모델 판단을 합친 종류. 주소로 정해지는 종류(뉴스, 논문 등)가 먼저. 그 밖의 회사 사이트에서 모델이 '업체 홍보 글'로
    보거나 주소가 고객 사례 페이지(/customers/, /case-studies/ 등)면 업체 홍보 글."""
    by_url = kind_of(url)
    if by_url not in (OTHER_KIND, PROMO):
        return by_url
    if model_kind == PROMO or by_url == PROMO:
        return PROMO
    return model_kind if model_kind in KINDS else OTHER_KIND


def grade_of(kind: str) -> int:
    return GRADE.get(kind, 3)


def is_korean(url: str, text: str = "", flag: bool = False) -> bool:
    host = urllib.parse.urlsplit(url).netloc.lower()
    if host.endswith(".kr") or flag:
        return True
    t = text or ""
    hangul = len(re.findall(r"[가-힣]", t))
    return bool(t) and hangul >= 0.3 * max(1, len(re.findall(r"[A-Za-z가-힣]", t)))


def _cited_span(text: str, start: int | None) -> str:
    """검색 정리에서 인용 표시 바로 앞 문장(그 출처를 인용한 글). 표시 위치를 모르면 빈 글."""
    if start is None or not text:
        return ""
    head = text[:max(0, start)]
    cut = max(head.rfind("\n"), head.rfind(". "), head.rfind("다. "), head.rfind("다.\n"))
    seg = head[cut + 1:] if cut >= 0 else head[-400:]
    if len(seg.strip()) < 15 and cut > 0:                          # 앞 문장까지
        prev = head[:cut]
        c2 = max(prev.rfind("\n"), prev.rfind(". "))
        seg = head[c2 + 1:]
    return re.sub(r"\s+", " ", seg).strip()[-500:]


def sources_from(results: list[dict], papers: list[dict], fetched_at: str) -> list[dict]:
    """출처 목록. 검색 결과의 citations(url_citation 주석)와 sources(web_search_call.action.sources), 학술 API 결과만.
    결과의 본문(text)에서 주소를 뽑지 않는다 — 모델이 본문에 쓴 주소는 링크로 쓰지 않는다. 인용 표시 앞 문장은 그 출처의
    '검색 정리 인용'으로 모은다(출처의 실제 글 일부)."""
    out: list[dict] = []
    seen: dict[str, int] = {}
    for r in results:
        for origin, items in (("url_citation", r.get("citations") or []), ("search_source", r.get("sources") or [])):
            for it in items:
                u = (it.get("url") or "").strip()
                if not re.match(r"https?://", u):
                    continue
                k = _norm_url(u)
                snip = _cited_span(r.get("text") or "", it.get("start_index")) if origin == "url_citation" else ""
                if k in seen:
                    s = out[seen[k]]
                    s["title"] = s["title"] or it.get("title") or ""
                    if snip and snip not in s["snippets"]:
                        s["snippets"].append(snip)
                    continue
                seen[k] = len(out)
                out.append({"id": f"S{len(out) + 1}", "url": u, "title": it.get("title") or "", "origin": origin,
                            "kind": kind_of(u), "fetched_at": fetched_at, "query": r.get("query_no"),
                            "snippets": [snip] if snip else []})
    for p in papers:
        k = _norm_url(p["url"])
        if k in seen:
            continue
        seen[k] = len(out)
        out.append({"id": f"S{len(out) + 1}", "url": p["url"], "title": p.get("title") or "", "origin": "openalex",
                    "kind": PAPER, "fetched_at": fetched_at, "year": p.get("year"), "snippets": [],
                    "abstract": p.get("abstract") or ""})
    return out


def _abstract(inv: dict | None) -> str:
    """OpenAlex 초록(낱말 → 자리 목록)을 글로."""
    if not inv:
        return ""
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)


def openalex(query: str, *, n: int = 3, timeout: float = 8.0, opener: Callable | None = None) -> list[dict]:
    """공개 학술 API(OpenAlex). 키 없이 부른다(공용 무료 한도). 이메일이나 개인정보를 넣지 않는다. DOI 있는 것만."""
    url = ("https://api.openalex.org/works?" + urllib.parse.urlencode(
        {"search": query, "per-page": str(n * 2), "select": "id,doi,title,publication_year,abstract_inverted_index"}))
    req = urllib.request.Request(url, headers={"User-Agent": "axagent-cases/1.0"})
    raw = (opener(req, timeout=timeout) if opener else urllib.request.urlopen(req, timeout=timeout, context=lk.ssl_context())).read()
    out = []
    for w in json.loads(raw).get("results") or []:
        doi = (w.get("doi") or "").strip()
        if not doi:
            continue
        u = doi if doi.startswith("http") else f"https://doi.org/{doi}"
        out.append({"url": u, "title": w.get("title") or "", "year": w.get("publication_year"),
                    "abstract": _abstract(w.get("abstract_inverted_index"))[:TEXT_CAP]})
        if len(out) >= n:
            break
    return out


def case_year(s: str) -> int | None:
    m = re.search(r"(19|20)\d{2}", s or "")
    return int(m.group(0)) if m else None


def source_text(s: dict, page: dict | None) -> str:
    """출처의 실제 글: 검색 정리에서 그 출처를 인용한 문장 + 열어 본 페이지 본문 일부 + 논문 초록(상한 TEXT_CAP)."""
    parts = []
    if s.get("snippets"):
        parts.append("검색 정리 인용: " + " / ".join(s["snippets"]))
    body = (page or {}).get("text") or ""
    if body:
        parts.append("본문 일부: " + body)
    if s.get("abstract"):
        parts.append("초록: " + s["abstract"])
    return "\n".join(parts)[:TEXT_CAP]


def _quote_in(q: str, text: str) -> bool:
    from axagent.coding.cause import quote_in

    return quote_in(q, text)


def line_problems(line: str) -> list[str]:
    """한 줄 형식 검사(코드). 걸리면 사유를 붙여 다시 쓰게 한다."""
    s = (line or "").strip()
    probs = []
    if not s:
        return ["한 줄이 비어 있음"]
    if len(s) > LINE_MAX or len(s) < LINE_MIN:
        probs.append(f"길이 {len(s)}자({LINE_MIN}~{LINE_MAX}자로)")
    hits = [w for w in NOUNY if w in s]
    if hits:
        probs.append(f"명사를 쌓은 말 {', '.join(hits)}")
    if "및" in s.split():
        probs.append("'및'으로 행동을 둘 이상 이음")
    if not re.search(r"[가-힣]기[.]?$", s) or re.search(r"[…]|\.\.\.", s):
        probs.append("동사의 '-기' 꼴로 끝나는 행동이 아님(말줄임표 없이)")
    if re.match(r"\s*(영업\s*담당(자)?(이|가|는)|이번\s*주(에)?)", s):
        probs.append("'영업 담당이'나 '이번 주에'로 시작함(행동만 쓴다)")
    flat = re.sub(r"\s", "", s)
    ex = re.sub(r"\s", "", EXAMPLE_LINE)
    if flat == ex or (len(flat) > 10 and (flat in ex or ex in flat)):
        probs.append("지시문의 예시 문장을 그대로 씀")
    return probs


def evidence_line(c: dict) -> str:
    """근거 줄 한 줄: 회사(업종, 연도) · 한 일 · 결과."""
    meta = ", ".join(x for x in (c.get("industry") or "", str(c.get("year") or "")) if x)
    return f"{c['company']}" + (f"({meta})" if meta else "") + f" · {c['action']} · {c['result']}"


def pick_evidence(good: list[dict], *, n: int = 3) -> list[dict]:
    """근거 줄 2~3개. 출처마다 하나. 10년 안 사례를 먼저(등급, 관련도 순), 오래된 사례는 마지막. 한국 출처가 있으면 하나 이상."""
    by_src: dict[str, dict] = {}
    for c in sorted(good, key=lambda c: (c["old"], c["grade"], -c["relevance"], not c["korean"], c["source_id"])):
        by_src.setdefault(c["source_id"], c)
    ranked = list(by_src.values())
    recent = [c for c in ranked if not c["old"]]
    old = [c for c in ranked if c["old"]]
    chosen = recent[:n]
    if len(chosen) < n:
        chosen += old[:n - len(chosen)]
    if not any(c["korean"] for c in chosen):
        kr = next((c for c in ranked if c["korean"] and c not in chosen), None)
        if kr is not None:
            if len(chosen) >= n:
                drop = next((c for c in reversed(chosen) if c["old"]), chosen[-1])
                chosen.remove(drop)
            chosen.append(kr)
    return sorted(chosen, key=lambda c: (c["old"], not c["korean"], c["grade"], -c["relevance"], c["source_id"]))


# --------------------------------------------------------------------------- 묶음 하나 조사


MAX_EXTRACT = 14                                # 사례 뽑기에 넣는 출처 수 상한(인용된 출처 먼저)
_ORIGIN_ORDER = {"url_citation": 0, "openalex": 1, "search_source": 2}


def _by_priority(srcs: list[dict]) -> list[dict]:
    """인용된 출처(검색 정리에 문장이 있는 것) → 논문 → 검색 출처 순. 검색 출처는 묶음마다 수십~백여 건이라 뒤로."""
    return sorted(srcs, key=lambda s: (_ORIGIN_ORDER.get(s.get("origin"), 3), int(s["id"][1:])))


def _fetch_all(srcs: list[dict], check_link: Callable[[str], dict]) -> dict[str, dict]:
    todo = _by_priority(srcs)[:MAX_FETCH]
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(lambda s: check_link(s["url"]), todo))
    return {s["id"]: r for s, r in zip(todo, res)}


def investigate(group: dict, *, llm: Any, run_id: str | None, guard: Any, banned: list[str], responses: list[str],
                refresh: bool = False, papers: bool = True, check_link: Callable[[str], dict] = lk.check,
                openalex_fn: Callable[[str], list[dict]] = openalex, review_model: str | None = None,
                max_queries: int = 4, today: date | None = None, old_years: int = 10, max_rewrites: int = 2,
                max_search_calls: int = MAX_SEARCH_CALLS, cost_cap: float = CAUSE_COST_CAP) -> dict:
    """묶음 하나의 시장 사례. 실패하면 status='조사 실패'(파이프라인은 멈추지 않음)."""
    today = today or date.today()
    fetched = time.strftime("%Y-%m-%d")
    sit = situation(group)
    out: dict[str, Any] = {"gid": group["gid"], "key": group.get("key"), "situation": sit, "status": FAILED,
                           "queries": [], "dropped_queries": [], "sources": [], "cases": [], "dropped_cases": [],
                           "evidence": [], "line": None, "review": None, "links": {}, "notes": [], "rewrites": [],
                           "method": "17부"}
    if not getattr(llm, "can_web_search", False):
        out["status"] = VIRTUAL
        return out
    use_cache = not refresh
    base = _spent(llm, run_id)

    def over(task: str) -> bool:
        """원인 하나당 비용 상한(17부 후속). 이번 원인에 쓴 비용 + 다음 호출의 최대 예상 비용이 상한을 넘으면 멈춘다."""
        if base is None:
            return False
        used = (_spent(llm, run_id) or 0.0) - base
        out["cost"] = round(used, 4)
        if used + RESERVE.get(task, 0.03) > cost_cap:
            out["notes"].append(f"원인당 비용 상한 {cost_cap:.2f}달러(지금 {used:.3f}달러)에 닿아 '{task}' 앞에서 멈춤")
            return True
        return False

    plan = llm.structured(SearchPlan, system=PLAN_SYS, user=situation_text(sit), task="cases_plan", run_id=run_id,
                          use_cache=use_cache)
    out["crisis_types"] = [c.model_dump() for c in plan.crisis_types[:2]]
    n_ko = max(1, (max_queries + 1) // 2)                       # 한국어 먼저(반 이상)
    qs = plan.queries_ko[:n_ko] + plan.queries_en[:max_queries - min(n_ko, len(plan.queries_ko))]
    kept, dropped = check_queries(qs, banned, responses)
    out["queries"], out["dropped_queries"] = kept, dropped
    if not kept:
        out["status"] = WEAK
        out["notes"].append("쓸 수 있는 검색어가 없음(모두 거래처 정보가 섞여 버림)")
        return out
    crisis = "; ".join(f"{c.name}: {c.description}" for c in plan.crisis_types[:2])
    results = []
    calls = 0
    for i, q in enumerate(kept, start=1):
        left = max_search_calls - calls
        if left <= 0:
            out["notes"].append(f"원인당 검색 호출 상한 {max_search_calls}번에 닿아 검색어 {len(kept) - i + 1}개를 보내지 않음")
            break
        if over("cases_search"):
            break
        r = llm.web_search(system=SEARCH_SYS, query=f"위기 유형: {crisis}\n고객 관계: {sit['고객 관계']}\n검색어: {q}",
                           task="cases_search", run_id=run_id, use_cache=use_cache, max_tool_calls=left)
        calls += int(r.get("calls") or 0)
        results.append({**r, "query_no": i})
    out["search_calls"] = calls
    found_papers: list[dict] = []
    if papers:                                     # 학술 검색어는 따로(17부 후속): 공급망 회복, 수요 감소 대응 같은 주제어
        acad = [q for q in (getattr(plan, "queries_academic", None) or []) if q.strip()][:2]
        acad = acad or [q for q in kept if re.search(r"[A-Za-z]", q)][:1]
        out["academic_queries"] = acad
        seen_urls: set[str] = set()
        for q in acad:
            try:
                for p in openalex_fn(q):
                    if p["url"] not in seen_urls:
                        seen_urls.add(p["url"])
                        found_papers.append(p)
            except Exception as e:  # 학술 API 실패는 그 출처만 뺀다
                out["notes"].append(f"학술 API 실패: {type(e).__name__}")
    srcs = sources_from(results, found_papers, fetched)
    out["sources"] = srcs
    if not srcs:
        out["status"] = WEAK
        out["notes"].append("검색 결과에 출처가 없음")
        return out
    # 출처마다 열어 보고(상태, 본문 일부) 실제 글을 모은다
    pages = _fetch_all(srcs, check_link)
    out["links"] = {k: {kk: vv for kk, vv in v.items() if kk != "text"} for k, v in pages.items()}
    texts = {s["id"]: source_text(s, pages.get(s["id"])) for s in srcs}
    for s in srcs:
        s["text_chars"] = len(texts[s["id"]])
    usable = [s for s in _by_priority(srcs) if texts[s["id"]] and (pages.get(s["id"]) or {}).get("state") != lk.BROKEN]
    usable = usable[:MAX_EXTRACT]
    if not usable:
        out["status"] = WEAK
        out["notes"].append("실제 글을 읽을 수 있는 출처가 없음")
        return out
    listing = "\n\n".join(f"[{s['id']}] {s['title'] or s['url']}\n주소: {s['url']}\n{texts[s['id']]}" for s in usable)
    if over("cases_extract"):
        out["status"] = WEAK
        return out
    cl = llm.structured(CaseList, system=EXTRACT_SYS, user=f"우리 묶음: {situation_text(sit)}\n위기 유형: {crisis}\n\n출처\n{listing}",
                        task="cases_extract", run_id=run_id, use_cache=use_cache)
    by_id = {s["id"]: s for s in srcs}
    notes = {n.source_id: n for n in cl.sources if n.source_id in by_id}
    for s in srcs:
        n = notes.get(s["id"])
        s["model_kind"] = n.kind if n else ""
        s["kind"] = final_kind(s["url"], s["model_kind"])
        s["grade"] = grade_of(s["kind"])
        s["publisher"] = n.publisher if n else ""
        s["korean"] = is_korean(s["url"], s.get("title", "") + " " + texts[s["id"]][:300], bool(n and n.korean))
        s["year"] = s.get("year") or (case_year(n.year) if n else None)
        s["label"] = PROMO if s["kind"] == PROMO else ""
    usable_ids = {s["id"] for s in usable}
    cases, dropped_cases = [], []
    for c in cl.cases:
        d = c.model_dump()
        why = ""
        if c.source_id not in usable_ids:
            why = "출처 목록에 없거나 글을 읽지 못한 출처"
        elif not (c.company.strip() and c.action.strip() and c.result.strip()):
            why = "회사, 한 일, 결과 중 빈 칸"
        elif not _quote_in(c.company, texts[c.source_id]):
            why = f"회사 이름 '{c.company}'이 출처 글에 없음"
        elif not c.action_quote.strip() or not _quote_in(c.action_quote, texts[c.source_id]):
            why = "한 일 문장이 출처 글에 그대로 없음"
        if why:
            dropped_cases.append({**d, "why": why})
            continue
        s = by_id[c.source_id]
        y = case_year(c.year) or s.get("year")
        d.update(year=y or "", old=bool(y and y < today.year - old_years), source_kind=s["kind"], grade=s["grade"],
                 korean=s["korean"], label=s["label"], date=str(y or ""))
        cases.append(d)
    out["dropped_cases"] = dropped_cases
    if not cases:
        out["status"] = WEAK
        out["notes"].append(f"출처 글에서 확인되는 사례가 없음(버린 사례 {len(dropped_cases)}건)")
        return out
    case_text = "\n\n".join(f"{i}. [{c['source_id']}] {c['company']}({c['industry']}, {c['year'] or '연도 모름'}) 위기: {c['crisis']}"
                            f" / 한 일: {c['action']} / 결과: {c['result']}\n출처 글: {texts[c['source_id']][:900]}"
                            for i, c in enumerate(cases, start=1))
    if over("cases_relevance"):
        out["status"] = WEAK
        out["cases"] = cases
        return out
    rel = llm.structured(RelevanceList, system=RELEVANCE_SYS,
                         user=f"우리 제품과 고객: {OUR_PRODUCT}\n우리 묶음 위기 유형: {crisis}\n고객 관계: {sit['고객 관계']}\n\n"
                              f"사례\n{case_text}",
                         task="cases_relevance", run_id=run_id, use_cache=use_cache, model=review_model)
    score = {it.case_no: it for it in rel.items}
    for i, c in enumerate(cases, start=1):
        it = score.get(i)
        c["relevance"] = int(it.score) if it else 0
        c["relevance_reason"] = it.reason if it else "점수 없음"
        c["relevance_quote"] = (it.quote or "").strip() if it else ""
        c["target_check"] = (it.target_check or "").strip() if it else ""
        if it is not None and not it.same_target:            # 19부: 낱말만 같고 다른 대상(농업용 필름 등)
            c["relevance_reason"] += f" (다른 대상: {c['target_check']})"
            c["relevance"] = 0
        if c["relevance"] >= 3 and not _quote_in(c["relevance_quote"], texts[c["source_id"]]):
            c["relevance_reason"] += " (근거 문장이 출처 글에 없어 버림)"
            c["relevance"] = 0
        c["link_state"] = (pages.get(c["source_id"]) or {}).get("state") or ""
    good = [c for c in cases if c["relevance"] >= 3 and c["link_state"] != lk.BROKEN]
    out["cases"] = cases
    ev = pick_evidence(good)
    out["evidence"] = [{**{k: c[k] for k in ("source_id", "company", "industry", "year", "action", "result", "grade",
                                             "korean", "old", "relevance", "relevance_quote")},
                        "kind": c["source_kind"], "url": by_id[c["source_id"]]["url"],
                        "tag": industry_tag(c["company"], c["industry"]),
                        "labels": [x for x in (c["label"], OLD if c["old"] else "") if x],
                        "text": evidence_line(c)} for c in ev]
    if len(ev) < 2:
        out["status"] = WEAK
        out["notes"].append(f"근거 사례가 {len(ev)}건(2건 미만: 관련도 3점 이상, 출처 글에서 확인, 링크 열림)")
        return out
    support = [c["source_id"] for c in ev]
    kinds = sorted({by_id[s]["kind"] for s in support})
    top_grade = min(c["grade"] for c in ev)
    if top_grade > 2:                              # 1~2등급 출처가 없으면 한 줄을 쓰지 않는다(쓸 모델 비용도 아낌)
        out["status"] = WEAK
        out["line"] = {"text": "", "source_ids": support, "kinds": kinds, "top_grade": top_grade, "hidden": True}
        if all(by_id[s]["kind"] == PROMO for s in support):          # 17부 후속: 참고(업체 홍보 글)로 접어서 보인다
            out["promo_only"] = True
            out["notes"].append(PROMO_ONLY)
        else:
            out["notes"].append("근거 사례가 모두 3등급(업체 홍보 글이나 종류를 알 수 없는 글)이라 한 줄을 쓰지 않음")
        return out
    ev_text = "\n".join(f"[{c['source_id']}] {evidence_line(c)}" for c in ev)
    ask = f"우리 묶음: {situation_text(sit)}\n위기 유형: {crisis}\n\n근거 사례\n{ev_text}"
    line, probs = "", []
    for k in range(max_rewrites + 1):
        if over("cases_line"):
            out["status"] = WEAK
            out["line"] = {"text": line, "source_ids": support, "kinds": kinds, "top_grade": top_grade, "hidden": True}
            return out
        user = ask if k == 0 else ask + f"\n\n지난 한 줄: {line}\n고칠 점: {'; '.join(probs)}. 이것을 고쳐 다시 쓴다."
        ol = llm.structured(OneLine, system=LINE_SYS, user=user, task="cases_line", run_id=run_id, use_cache=use_cache)
        line = drop_evidence_ids((ol.line or "").strip())     # 16부: 한 줄에 근거 ID가 남지 않게
        probs = line_problems(line)
        if guard is not None and line:
            probs += [f"금지 표현 '{v.matched}'" for v in guard.check(line, "all")]
        out["rewrites"].append({"line": line, "problems": probs})
        if not probs:
            break
    out["line"] = {"text": line, "source_ids": support, "kinds": kinds, "top_grade": top_grade}
    if probs:
        out["status"] = WEAK
        out["line"]["hidden"] = True
        out["notes"].append(f"한 줄 형식 검사를 {max_rewrites}번 다시 써도 통과하지 못함: {'; '.join(probs)}")
        return out
    if over("cases_review"):
        out["status"] = WEAK
        out["line"]["hidden"] = True
        return out
    rv = llm.structured(CaseReview, system=REVIEW_SYS, user=f"한 줄: {line}\n\n근거 사례\n{ev_text}",
                        task="cases_review", run_id=run_id, use_cache=False, model=review_model)
    out["review"] = rv.model_dump()
    if rv.verdict.strip() != "통과":
        out["status"] = WEAK
        out["line"]["hidden"] = True
        out["notes"].append("검토 반려: " + rv.reason)
        return out
    out["status"] = FOUND
    return out


def _spent(llm: Any, run_id: str | None) -> float | None:
    """이 실행에서 지금까지 쓴 실제 비용. 셀 수 없는 LLM(시험용 녹화본)이면 None(원인당 상한을 걸지 않음)."""
    if run_id is None or not callable(getattr(llm, "spent", None)):
        return None
    try:
        return float(llm.spent(run_id)[1] or 0.0)
    except Exception:  # noqa: BLE001
        return None


def visible_sources(res: dict) -> list[dict]:
    """화면에 내보내는 출처: 열림 또는 자동 확인 안 됨. 열리지 않음과 확인하지 않은 출처는 빼고, 검색 결과 주소만(본문 주소 없음)."""
    out = []
    for s in res.get("sources") or []:
        chk = (res.get("links") or {}).get(s["id"])
        if chk and chk.get("state") in (lk.OPEN, lk.UNVERIFIED):
            out.append({**s, "state": chk["state"], "status": chk.get("status"), "final_url": chk.get("final_url"),
                        "page_title": chk.get("title")})
    return out
