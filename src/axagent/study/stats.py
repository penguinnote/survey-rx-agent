"""조사 모드 계산 기준 (설계 A-11). 비율 구간, 두 비율 차이 구간, 필요 표본 수, 감지 가능한 최소 변화, 표본 부족.

모두 코드가 계산한다. 같은 입력이면 같은 숫자.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Z95 = 1.959963984540054        # 양측 0.05
Z_POWER80 = 0.8416212335729143  # 검정력 0.8
MIN_N = 30                     # 표본 부족 기준: 30명 미만
MAX_HALF = 0.15                # 또는 Wilson 구간 반폭 15%p 초과


@dataclass(frozen=True)
class Rate:
    """비율 하나. 분자, 분모, 비율, Wilson 95% 구간."""
    num: int
    den: int

    @property
    def p(self) -> float | None:
        return None if not self.den else self.num / self.den

    @property
    def ci(self) -> tuple[float, float] | None:
        return wilson(self.num, self.den)

    @property
    def half(self) -> float | None:
        c = self.ci
        return None if c is None else (c[1] - c[0]) / 2

    @property
    def short(self) -> bool:
        return sample_short(self.num, self.den)

    def as_dict(self) -> dict:
        c = self.ci
        return {"num": self.num, "den": self.den, "p": self.p, "lo": c[0] if c else None, "hi": c[1] if c else None,
                "short": self.short}


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """Wilson 점수 구간. n이 0이면 None."""
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def sample_short(k: int, n: int) -> bool:
    """표본 부족: 30명 미만이거나 Wilson 구간 반폭이 15%p 초과."""
    if n < MIN_N:
        return True
    lo, hi = wilson(k, n)
    return (hi - lo) / 2 > MAX_HALF


def overlap(a: tuple[float, float] | None, b: tuple[float, float] | None) -> bool:
    """두 구간이 겹치는지. 하나라도 없으면 겹침으로 본다(판단 보류)."""
    if a is None or b is None:
        return True
    return not (a[1] < b[0] or b[1] < a[0])


def diff_ci(k1: int, n1: int, k2: int, n2: int, z: float = Z95) -> tuple[float, float, float] | None:
    """두 비율 차이(p2 - p1)와 95% 구간. 정규 근사, 합치지 않은 분산."""
    if n1 <= 0 or n2 <= 0:
        return None
    p1, p2 = k1 / n1, k2 / n2
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    d = p2 - p1
    return d, d - z * se, d + z * se


def judge(k1: int, n1: int, k2: int, n2: int) -> str:
    """판정 기준(A-10): 차이 구간 하한 > 0 상승, 상한 < 0 하락, 0을 포함하면 판단 불가."""
    r = diff_ci(k1, n1, k2, n2)
    if r is None:
        return "판단 불가"
    _, lo, hi = r
    if lo > 0:
        return "상승"
    if hi < 0:
        return "하락"
    return "판단 불가"


def sample_size(p1: float, delta: float, z_a: float = Z95, z_b: float = Z_POWER80) -> int:
    """두 비율 비교에 필요한 회당 응답 수(양측 0.05, 검정력 0.8). H0 쪽은 합친 비율, H1 쪽은 각 비율의 분산.
    반올림(시험값 12%에서 +5%p 777명, +10%p 220명)."""
    p2 = p1 + delta
    if delta == 0 or not 0 < p2 < 1:
        raise ValueError("변화가 0이거나 비율이 0과 1 사이를 벗어남")
    pb = (p1 + p2) / 2
    num = z_a * math.sqrt(2 * pb * (1 - pb)) + z_b * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
    return int(round(num * num / (delta * delta)))


def mde(p1: float, n: int, z_a: float = Z95, z_b: float = Z_POWER80) -> float | None:
    """감지 가능한 최소 변화(올라가는 쪽). 회당 n명으로 sample_size를 거꾸로 푼다(0.1%p 단위로 올림)."""
    if n <= 0:
        return None
    for i in range(1, int((1 - p1) * 1000)):
        d = i / 1000
        if sample_size(p1, d, z_a, z_b) <= n:
            return d
    return None


def verdict_phrase(k1: int, n1: int, k2: int, n2: int) -> str:
    """설문 KPI 판정 문구(C-추가25 3-1). '캠페인 전후'만 쓰고 '캠페인 효과'는 판매 KPI 이중 차이에만.
    구간 경계를 먼저('최소 +1.6%p 상승'). 판단 불가에는 '효과 없음 아님'과 판정에 필요한 회당 응답 수."""
    d = diff_ci(k1, n1, k2, n2)
    if not d:
        return "캠페인 전후 판단 불가 · 응답 없음"
    diff, lo, hi = d
    if lo > 0:
        return f"캠페인 전후 최소 {lo * 100:+.1f}%p 상승"
    if hi < 0:
        return f"캠페인 전후 최소 {abs(hi) * 100:.1f}%p 하락"
    p1 = k1 / n1
    try:
        need = sample_size(p1, diff) if abs(diff) >= 0.001 else None
    except ValueError:
        need = None
    return "캠페인 전후 판단 불가 · 효과 없음 아님 · " + (f"이 차이를 판정하려면 회당 약 {need:,}명" if need else "차이가 0에 가까움")


def pct(v: float | None, digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:.{digits}f}%"


def pp(v: float | None, digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:+.{digits}f}%p"
