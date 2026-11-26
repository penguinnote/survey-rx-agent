"""조사 모드 데이터 파일 읽기 (docs/assets/study). 문항 묶음, 브랜드 사전, 묶음표, 문장 모음, 구성 요소, 가정값, 설정값.

AX_STUDY_ASSETS_DIR로 복사본 폴더를 줄 수 있다(기존 AX_ASSETS_DIR 방식과 같음).
"""

from __future__ import annotations

import csv
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DIR = ROOT / "docs" / "assets" / "study"
REFERENCE = ROOT / "data" / "study_reference.json"      # 참고 값 JSON(있을 때만, 커밋하지 않음)

ROLES = ("브랜딩 마케터", "영업 담당자", "MD")
ROLE_LABEL = {"브랜딩 마케터": "브랜드 마케팅", "영업 담당자": "영업", "MD": "MD", "브랜딩": "브랜드 마케팅", "영업": "영업"}   # C-추가26 H-9 화면 이름
ROLE_SHORT = {"브랜딩 마케터": "브랜딩", "영업 담당자": "영업", "MD": "MD"}
SHORT_ROLE = {v: k for k, v in ROLE_SHORT.items()}
FIXED, AI, STAFF = "고정", "AI 제안", "담당자 추가"
PURPOSES = ("탐색", "검증")
STAGES = ("기준선", "캠페인 중", "종료 후")
PINNED = ("기타", "해당 없음", "아는 것 없음", "본 적 없음", "계획 없음", "모르겠음", "망설이지 않음")


def assets_dir() -> Path:
    return Path(os.getenv("AX_STUDY_ASSETS_DIR") or DEFAULT_DIR)


def _split(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(";") if x.strip()]


@lru_cache(maxsize=64)
def _read(path: str, mtime: float) -> tuple[dict, ...]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return tuple(dict(r) for r in csv.DictReader(f))


def read_csv(name: str) -> list[dict]:
    p = assets_dir() / name
    return [dict(r) for r in _read(str(p), p.stat().st_mtime)]


def settings() -> dict[str, str]:
    return {r["항목"]: r["값"] for r in read_csv("settings.csv")}


def setting_num(name: str, default: float = 0.0) -> float:
    v = settings().get(name, "")
    if "/" in v:
        a, b = v.split("/", 1)
        return float(a) / float(b)
    try:
        return float(v)
    except ValueError:
        return default


def businesses() -> dict[str, dict]:
    out = {}
    for r in read_csv("businesses.csv"):
        out[r["사업"]] = {"name": r["사업"], "segments": _split(r["대상 고객층"]), "touchpoints": _split(r["접점"]),
                         "pack": r["문항 묶음"], "product": r["상품·주제 예"], "source": r["출처"]}
    return out


def channels() -> dict[str, dict]:
    return {r["모집 채널"]: {"name": r["모집 채널"], "exposed": r["브랜드 노출"] == "노출", "tablet": r["태블릿 모드"] == "예",
                          "extension": r["확장"] == "예", "note": r["설명"]} for r in read_csv("channels.csv")}


def pack(business: str) -> dict:
    """사업의 문항 묶음. 인스탁스는 완성 묶음(JSON, 조건 포함), 나머지는 얕은 묶음(CSV, 고정 문항만)."""
    b = businesses()[business]
    if b["pack"].endswith(".json"):
        p = assets_dir() / b["pack"]
        return json.loads(p.read_text(encoding="utf-8"))
    qs = []
    for r in read_csv(b["pack"]):
        if r["사업"] != business:
            continue
        q = {"qid": r["문항 ID"], "no": int(r["번호"]), "text": r["문구"], "qtype": r["형식"], "options": _split(r["보기"]),
             "source": r["출처"] or FIXED, "audience": r["대상"] or "전원", "condition": [],
             "uses": {"metric": r["쓰임"], "roles": list(ROLE_SHORT.values())}}
        if "14세 미만" in q["options"]:
            q["terminate_if"] = ["14세 미만"]
        if q["no"] <= 1 and q["qtype"] == "짧은 주관식":
            q["before_brand"] = True
        qs.append(q)
    return {"business": business, "pack": f"{business} 기본 문항", "depth": "얕음", "time_cap_seconds": 270,
            "max_per_person": 17, "company_name": "한국후지필름",
            "intro": "짧은 설문이에요. 약 2분 걸리고 익명으로 받습니다. 14세 이상만 답할 수 있어요. 이름과 연락처는 묻지 않습니다.",
            "questions": qs, "branches": [], "sales_only_metrics": []}


def brand_rows(extra: list[dict] | None = None) -> list[dict]:
    """브랜드 사전(버전 1 파일) + 사람이 확인해 더한 줄(조사마다 다음 버전으로 저장)."""
    rows = [{"term": r["표기"], "brand": r["브랜드"], "kind": r["종류"], "version": int(r["버전"] or 1)}
            for r in read_csv("brand_dictionary.csv")]
    return rows + list(extra or [])


def clusters() -> list[dict]:
    return [{"aspect": r["측면"], "cid": r["묶음 ID"], "name": r["이름"], "keywords": _split(r["열쇠말"]),
             "gift": r["선물 이야기"] == "예"} for r in read_csv("clusters.csv")]


ASPECTS = {"순간": "순간", "함께": "함께하는 사람", "나눔": "나누는 방식"}


def sentences() -> list[dict]:
    return read_csv("moment_sentences.csv")


def components(business: str = "인스탁스", role: str | None = None) -> list[dict]:
    out = []
    for r in read_csv("components.csv"):
        if r["사업"] != business or (role and r["역할"] != role):
            continue
        out.append({"business": r["사업"], "role": r["역할"], "kind": r["종류"], "name": r["이름"],
                    "unit_cost": float(r["단가"]), "unit_label": r["단가 단위"], "qty_unit": r["수량 단위"],
                    "qty": {"소": float(r["소"]), "중": float(r["중"]), "대": float(r["대"])},
                    "min_spend": float(r["최소 집행 금액"] or 0),
                    "reach_per_unit": float(r["단위당 노출"]) if r.get("단위당 노출") else None, "prep_days": int(r["준비 기간"] or 0),
                    "rate": float(r["참여율"]) if r["참여율"] else None, "segments": _split(r["맞는 고객층"]),
                    "interests": _split(r["맞는 관심사"]), "fit_channels": _split(r["맞는 채널"]),
                    "touchpoints": _split(r["정보 접점"]), "evidence_option": r["근거 문항 보기"],
                    "stage": r["순서"], "source": r["출처"]})
    return out


def assumptions() -> dict[str, dict]:
    out = {}
    for r in read_csv("assumptions.csv"):
        v = r["값"]
        out[r["항목"]] = {"name": r["항목"], "value": float(v) if v not in ("", None) else None, "unit": r["단위"],
                         "source": r["출처"], "lo": r["하한"], "hi": r["상한"], "note": r["설명"]}
    return out


def reference() -> dict[str, Any]:
    """참고 값 JSON(data/study_reference.json 또는 AX_STUDY_REFERENCE). 없으면 빈 사전 → 화면에 '참고 자료 없음'."""
    p = Path(os.getenv("AX_STUDY_REFERENCE") or REFERENCE)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
