"""섹터와 세부 업종 (11/23 24부). 고객을 섹터와 세부 업종 두 단계로 나누고 ETF처럼 업종 지수를 비중대로 합친다.

- 표: docs/assets/sectors.csv(섹터, 세부 업종, 다른 이름, 설명, 금액 단위, 고객 유형), occasion_codebook.csv(개인 고객 사용 상황),
  sector_market_size.csv(외부 시장 크기, 있으면 비교용 지수. 출처 칸 필수).
- 실행 설정 `sectors`가 켜진 실행에서만 쓴다(pipelines 'sectors' 단계). 섹터 정보가 없는 실행은 예전과 똑같이 동작한다.
- 섹터와 업종 이름은 코드에 박지 않는다. 고객 유형과의 대응도 표의 '고객 유형' 칸에서 읽는다(가정, 회사 데이터로 고침).
"""

from __future__ import annotations

import csv
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from axagent.refdata import DEFAULT_ASSETS_DIR

SECTORS_FILE, OCCASION_FILE, MARKET_FILE = "sectors.csv", "occasion_codebook.csv", "sector_market_size.csv"
WON, PRINTS = "원", "매수"
VIRTUAL_TAG = "가상 분류"
NEEDS_CHECK = "분류 확인 필요"


class SK:
    """섹터 설정값(thresholds.csv). 표에 없으면 기본값을 쓴다(예전 자산 묶음과도 맞게)."""

    LOW_CONF = ("분류 확인 필요 확신도", 60.0)
    MIN_INDUSTRY = ("업종 표본 최소 거래처", 5.0)
    MIN_LINE = ("업종 선 최소 거래처", 2.0)
    COLOR_RANGE = ("분야 지도 색 범위", 15.0)
    FIRST_MONTHS = ("처음 구매 기간", 3.0)
    STEADY_MONTHS = ("꾸준히 구매 최소 개월", 3.0)
    LAPSE_MONTHS = ("재구매 끊김 개월", 3.0)
    ADJ_FULL = ("업종 흐름 뺀 하락 만점 폭", 50.0)
    GROUP_MIN = ("대조군 최소 대상 수", 20.0)
    SWING_K = ("평소 흔들림 배수", 2.0)
    SMALL_MONTHS = ("표본 적음 최소 매출 달", 6.0)
    SMALL_REVENUE = ("표본 적음 연 매출", 1000000.0)
    RISK_HIGH = ("위험 등급 높음 상위", 10.0)
    RISK_MID = ("위험 등급 중간 상위", 30.0)
    TIMING_MONTHS = ("실행 시기 데이터 최소 개월", 24.0)

    @staticmethod
    def get(th: Any, item: tuple[str, float]) -> float:
        name, default = item
        try:
            return float(th.num(name)) if th is not None and name in th else default
        except Exception:  # noqa: BLE001
            return default


def norm(s: Any) -> str:
    return re.sub(r"[\s·_\-/]+", "", unicodedata.normalize("NFC", str(s or ""))).lower()


def _read(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]


def _split(v: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,|]", v or "") if x.strip()]


@dataclass
class Industry:
    sector: str
    name: str
    aliases: list[str]
    description: str = ""
    unit: str = WON
    customer_type: str = ""


@dataclass
class Occasion:
    code: str
    name: str
    definition: str = ""
    examples: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)


@dataclass
class SectorBook:
    industries: list[Industry]
    occasions: list[Occasion] = field(default_factory=list)
    market: list[dict[str, Any]] = field(default_factory=list)       # 외부 시장 크기(출처 있는 줄만)
    warnings: list[str] = field(default_factory=list)

    @property
    def sectors(self) -> list[str]:
        return list(dict.fromkeys(i.sector for i in self.industries))

    def industry(self, name: str | None) -> Industry | None:
        n = norm(name)
        return next((i for i in self.industries if norm(i.name) == n), None)

    def sector_of(self, industry: str | None) -> str | None:
        i = self.industry(industry)
        return i.sector if i else None

    def industries_of(self, sector: str) -> list[Industry]:
        return [i for i in self.industries if i.sector == sector]

    def match(self, value: Any) -> Industry | None:
        """칸 값(업종 이름, 섹터 이름, 다른 이름)을 세부 업종으로. 섹터 이름만 오면 그 섹터 업종이 하나일 때만."""
        n = norm(value)
        if not n:
            return None
        for i in self.industries:
            if n == norm(i.name) or n in {norm(a) for a in i.aliases}:
                return i
        hits = [i for i in self.industries if norm(i.sector) == n]
        return hits[0] if len(hits) == 1 else None

    def keyword_hits(self, text: str, *, types: set[str] | None = None) -> list[tuple[Industry, int]]:
        """글 속 다른 이름 낱말 수(가상 분류). types를 주면 그 고객 유형에 대응하는 섹터만."""
        t = norm(text)
        out = []
        for i in self.industries:
            if types and i.customer_type and i.customer_type not in types:
                continue
            n = sum(1 for a in i.aliases if norm(a) and norm(a) in t)
            if n:
                out.append((i, n))
        return sorted(out, key=lambda x: (-x[1], self.industries.index(x[0])))

    def sectors_for_type(self, ctype: str | None) -> list[str]:
        return list(dict.fromkeys(i.sector for i in self.industries if i.customer_type and i.customer_type == ctype))

    def occasion(self, code_or_name: str | None) -> Occasion | None:
        n = norm(code_or_name)
        return next((o for o in self.occasions if norm(o.code) == n or norm(o.name) == n), None)


def load_book(assets_dir: Path | str | None = None) -> SectorBook:
    d = Path(assets_dir or os.getenv("AX_ASSETS_DIR") or DEFAULT_ASSETS_DIR)
    warnings: list[str] = []
    inds = []
    for r in _read(d / SECTORS_FILE):
        if not r.get("섹터") or not r.get("세부 업종"):
            continue
        unit = r.get("금액 단위") or WON
        if unit not in (WON, PRINTS):
            warnings.append(f"{SECTORS_FILE}: {r['세부 업종']}의 금액 단위 '{unit}'는 원 또는 매수여야 함(원으로 봄)")
            unit = WON
        inds.append(Industry(r["섹터"], r["세부 업종"], _split(r.get("다른 이름", "")), r.get("설명", ""), unit,
                             r.get("고객 유형", "")))
    occ = [Occasion(r["상황 코드"], r.get("이름", ""), r.get("정의", ""), _split(r.get("포함 예시", "")), _split(r.get("다른 이름", "")))
           for r in _read(d / OCCASION_FILE) if r.get("상황 코드")]
    market = []
    for r in _read(d / MARKET_FILE):                 # 24부: 읽는 구조만. 출처 없는 줄은 쓰지 않음
        if not (r.get("출처") or "").strip():
            warnings.append(f"{MARKET_FILE}: {r.get('섹터', '')} {r.get('세부 업종', '')} 줄은 출처가 없어 쓰지 않음")
            continue
        try:
            size = float(str(r.get("시장 크기", "")).replace(",", ""))
        except ValueError:
            warnings.append(f"{MARKET_FILE}: {r.get('섹터', '')} 시장 크기가 숫자가 아님")
            continue
        market.append({"sector": r.get("섹터", ""), "industry": r.get("세부 업종", ""), "size": size, "source": r["출처"]})
    return SectorBook(inds, occ, market, warnings)


def enabled(config: dict[str, Any] | None) -> bool:
    """이 실행에서 섹터를 쓰는가(실행 설정 sectors). 없거나 거짓이면 예전과 똑같이 동작."""
    v = (config or {}).get("sectors")
    return bool(v) and str(v).lower() not in ("0", "false", "off", "no", "아니오")
