"""회차 마감 뒤 (B10 시간 앞당기기, 무응답 처리, 기대와 실제). 시연 실행에서만 시간을 앞당겨 다음 회차를 흉내 낸다.

무응답 처리 (실제 규칙)
- 마감까지 답이 없는 설문과 인터뷰 대상은 다시 보내기 한 번. 그래도 답이 없으면 다음 회차 사각지대 신호(구조적 공백)에 넣는다.
- 연속 무응답이 '끊김 연속 무응답'(설정값 표, 2회차) 이상이면 끊김. 인터뷰 무응답 한 번으로는 끊김이 되지 않는다.

가상 결과 (시연용, 실제 효과가 아님)
- 다음 회차 응답 도착, 늦게 온 답, 무응답과 처방 결과는 씨앗을 넣은 무작위로 만든 '가상 결과 예시'다. 숫자마다 이 꼬리표를 붙인다.
- 처방 결과는 예상 효과의 가운데(기대값) 둘레에서 위아래로 흔들리게, 예상 범위 반폭의 30~80%만큼(범위 안, 11/21). 늘 아래쪽에
  두면 '계획이 늘 틀린다'로 읽혀서 바꿈. 대조군과의 차이는 레버 증가율 하한의 절반(작게).
"""

from __future__ import annotations

import math
import random
from typing import Any

VIRTUAL = "가상 결과 예시"
FIRST_RATE, RESEND_RATE = 0.7, 0.3       # 가상: 마감 전 응답 비율, 다시 보낸 뒤 응답 비율
SWING = (0.3, 0.8)                       # 가상 처방 결과: 기대값 둘레, 예상 범위 반폭에 대한 흔들림 비율
EXEC_RATE = 0.85                         # 가상: 승인된 처방 중 회차 마감까지 실행된 비율
NEXT_MONTHS = 3                          # 가상: 다음 회차 마감까지 개월 수(사업 효과 화면의 오늘 뒤 실제)
RATE_BAND = 0.05                         # 가상: 다음 회차 응답률은 지금 응답률에서 ±5%p 안
CONTROL_NOISE = 0.03                     # 가상: 대조군 비교의 1인 구매 흔들림(3%). 10%면 대조군 3명일 때 심은 차이보다 크게 벌어짐


def deadline(recipients: list[str], *, seed: str, first_rate: float = FIRST_RATE,
             resend_rate: float = RESEND_RATE, current_rate: float | None = None) -> dict[str, list[str]]:
    """마감까지 응답(가상), 다시 보내기 한 번, 늦게 온 답, 끝내 무응답. 같은 씨앗이면 같은 결과.
    current_rate(지금 응답률)를 주면 다음 회차 응답률이 그 값에서 ±RATE_BAND(5%p) 안에 들게 응답할 사람 수를 정하고,
    그중 마감 전 응답과 다시 보낸 뒤 응답의 비율만 first_rate, resend_rate를 따른다(11/21)."""
    rng = random.Random(f"마감|{seed}")
    if current_rate is not None and recipients:
        people = sorted(recipients)
        n = len(people)
        lo, hi = math.ceil(n * max(0.0, current_rate - RATE_BAND) - 1e-9), math.floor(n * min(1.0, current_rate + RATE_BAND) + 1e-9)
        k = round(n * (current_rate + rng.uniform(-RATE_BAND, RATE_BAND)))
        k = min(max(k, lo), hi) if lo <= hi else round(n * current_rate)
        answer = set(rng.sample(people, k))
        share = first_rate / (first_rate + (1 - first_rate) * resend_rate)     # 응답한 사람 중 마감 전에 답한 몫
        ordered = [c for c in people if c in answer]
        first = sorted(rng.sample(ordered, round(len(ordered) * share)))
        resent = [c for c in people if c not in first]
        late = [c for c in resent if c in answer]
        return {"responded": first, "resent": resent, "late": late, "missing": [c for c in resent if c not in answer]}
    first = [c for c in sorted(recipients) if rng.random() < first_rate]
    resent = [c for c in sorted(recipients) if c not in first]
    late = [c for c in resent if rng.random() < resend_rate]
    missing = [c for c in resent if c not in late]
    return {"responded": first, "resent": resent, "late": late, "missing": missing}


ACCOUNTS, PERSONAL = "거래처", "개인 고객"


def deadline_split(groups: dict[str, list[str]], *, seed: str, rates: dict[str, float | None],
                   fixed: set[str] = frozenset({ACCOUNTS}), first_rate: float = FIRST_RATE,
                   resend_rate: float = RESEND_RATE) -> dict[str, Any]:
    """21부: 받는 사람을 거래처와 개인 고객으로 나눠 다음 회차 응답을 만든다. 같은 씨앗이면 같은 결과.
    - fixed(거래처): 가정대로 마감 전 응답 first_rate(70%), 다시 보낸 뒤 응답 resend_rate(30%)를 사람 수로 정확히 맞춘다
      (반올림은 0.5 올림). 영업 담당이 방문하거나 QR로 받는 곳이라 지금 응답률(대개 80% 안팎)과도 맞는다.
    - 나머지(개인 고객): 문자 링크 응답이 적어, 다음 회차 응답률을 지금 응답률 ±5%p 안에 둔다(11/21 규칙, deadline).
    예전에는 받는 사람 전체를 지금 응답률(개인 고객 30명이 끌어내린 25.7%)로 정해 '마감 전 응답 70%' 가정과 결과(7/35곳)가
    어긋나 보였다."""
    out: dict[str, Any] = {"responded": [], "resent": [], "late": [], "missing": [], "by_group": {}}
    for label, codes in groups.items():
        people = sorted(set(codes))
        if not people:
            continue
        if label in fixed:
            rng = random.Random(f"마감|{seed}|{label}")
            first = sorted(rng.sample(people, int(len(people) * first_rate + 0.5)))
            resent = [c for c in people if c not in first]
            late = sorted(rng.sample(resent, int(len(resent) * resend_rate + 0.5)))
            g = {"responded": first, "resent": resent, "late": late, "missing": [c for c in resent if c not in late],
                 "rule": f"마감 전 응답 {first_rate:.0%}, 다시 보낸 뒤 응답 {resend_rate:.0%}"}
        else:
            cur = rates.get(label)
            g = dict(deadline(people, seed=f"{seed}|{label}", first_rate=first_rate, resend_rate=resend_rate, current_rate=cur))
            g["rule"] = (f"지금 응답률 {cur:.0%}에서 ±{RATE_BAND * 100:.0f}%p" if cur is not None
                         else f"마감 전 응답 {first_rate:.0%}, 다시 보낸 뒤 응답 {resend_rate:.0%}")
        g["n"] = len(people)
        out["by_group"][label] = g
        for k in ("responded", "resent", "late", "missing"):
            out[k] += g[k]
    for k in ("responded", "resent", "late", "missing"):
        out[k] = sorted(out[k])
    return out


def next_signals(blindspots: list[dict], missing: list[str], *, cut_consecutive: int) -> list[dict]:
    """끝내 무응답인 거래처를 다음 회차 사각지대 신호에 넣는다. 연속 무응답이 기준 이상이면 끊김."""
    out = []
    by = {b["code"]: b for b in blindspots}
    for code in missing:
        b = by.get(code)
        if b is None:
            continue
        run = int(b.get("consecutive_missing") or 0) + 1
        cut = run >= cut_consecutive
        out.append({"code": code, "지금 단계": b["stage"], "연속 무응답": run,
                    "다음 회차": "끊김" if cut else "구조적 공백 신호 반영(단계는 다음 회차 점수로 정함)",
                    "이유": (f"{run}회차 연속 무응답이라 점수와 관계없이 끊김" if cut
                           else "다시 보내도 답이 없어 무응답 신호에 넣음. 무응답 한 번으로는 끊김이 아님")})
    return out


def interview_deadline(sessions: list[Any], *, seed: str) -> list[dict]:
    """마감 때 아직 답이 없는 인터뷰(사장 답이 한 번도 없는 대화). 다시 보내기 한 번, 그래도 없으면 무응답."""
    rng = random.Random(f"인터뷰 마감|{seed}")
    out = []
    for s in sessions:
        if s.demo or s.done or any(t.role == "사장" for t in s.turns):
            continue
        late = rng.random() < RESEND_RATE
        out.append({"sid": s.sid, "account": s.account, "다시 보냄": True,
                    "결과": f"다시 보낸 뒤 답함 ({VIRTUAL})" if late else f"끝내 무응답 ({VIRTUAL})", "missing": not late})
    return out


def execution(rows: list[dict], *, seed: str, rate: float = EXEC_RATE) -> list[dict]:
    """승인된 처방(액션플랜 줄)마다 회차 마감까지 실행됐는지(가상). 실행 수는 줄 수 × rate를 내린 값(1건 이상)이고,
    어느 줄이 빠지는지만 씨앗으로 고른다. 같은 씨앗이면 같은 결과."""
    rng = random.Random(f"실행|{seed}")
    k = max(1, math.floor(len(rows) * rate + 1e-9)) if rows else 0
    ran = set(rng.sample(range(len(rows)), k))
    return [{"대상": r["대상"], "액션": r["액션"], "실행": i in ran, "꼬리표": VIRTUAL} for i, r in enumerate(rows)]


def effects(rows: list[dict], prescriptions: list[dict], *, seed: str, executed: list[dict] | None = None) -> list[dict]:
    """처방별 예상 효과 범위와 가상 결과. 가상 결과는 기대값(범위 가운데) 둘레에서 위아래로, 범위 안에서 뽑는다.
    executed를 주면 실행되지 않은 처방은 결과 없이 '실행 안 됨'으로 둔다."""
    rng = random.Random(f"효과|{seed}")
    by = {(p["target"], p["action_id"]): p for p in prescriptions}
    ran = None if executed is None else {(e["대상"], e["액션"]) for e in executed if e.get("실행")}
    out = []
    for r in rows:
        aid = r["액션"].split(" ")[0]
        p = by.get((r["대상"], aid))
        n = (p or {}).get("numbers") or {}
        lo, hi = n.get("effect_lo"), n.get("effect_hi")
        if lo is None or hi is None:
            out.append({"대상": r["대상"], "액션": r["액션"], "예상 효과(월, 원)": "세지 못함", "가상 결과(월, 원)": "",
                        "꼬리표": VIRTUAL})
            continue
        if ran is not None and (r["대상"], r["액션"]) not in ran:
            rng.uniform(*SWING), rng.choice((1, -1))      # 실행 여부와 관계없이 다른 처방의 가상 결과가 그대로이게
            out.append({"대상": r["대상"], "액션": r["액션"], "예상 효과(월, 원)": f"{lo:,.0f}~{hi:,.0f}",
                        "가상 결과(월, 원)": f"실행 안 됨 ({VIRTUAL})", "꼬리표": VIRTUAL, "_lo": lo, "_hi": hi})
            continue
        v = (lo + hi) / 2 + (hi - lo) / 2 * rng.uniform(*SWING) * rng.choice((1, -1))
        out.append({"대상": r["대상"], "액션": r["액션"], "예상 효과(월, 원)": f"{lo:,.0f}~{hi:,.0f}",
                    "가상 결과(월, 원)": f"{v:,.0f} ({VIRTUAL})", "꼬리표": VIRTUAL, "_lo": lo, "_hi": hi, "_v": v})
    return out


SMALL_SAMPLE = "표본 적음, 효과 판단 불가"


def small_sample(n_sent: int, n_control: int, min_n: int) -> bool:
    """보낸 쪽이나 대조군 한쪽이라도 min_n(설정값 표 '대조군 효과 판단 최소 인원')보다 적으면 효과를 판단할 수 없다."""
    return min(n_sent, n_control) < min_n


def control_compare(send_ids: list[str], control_ids: list[str], *, base: float, uplift: float,
                    seed: str, min_n: int = 30) -> dict | None:
    """개인 고객 발송: 보낸 쪽과 대조군의 다음 회차 1인 필름 구매(가상). 차이는 uplift(레버 증가율 하한의 절반)로 작게 심는다.
    그룹별 인원을 늘 함께 두고, 한쪽이라도 min_n보다 적으면 '표본 적음, 효과 판단 불가'를 붙인다."""
    if not control_ids or not send_ids:
        return None
    rng = random.Random(f"대조군|{seed}")

    def draw(n: int, lift: float) -> float:
        return sum(max(0.0, base * (1 + lift) + rng.gauss(0, base * CONTROL_NOISE)) for _ in range(n)) / n

    sent, ctl = draw(len(send_ids), uplift), draw(len(control_ids), 0.0)
    return {"보낸 쪽 1인 평균": round(sent, 2), "대조군 1인 평균": round(ctl, 2), "차이": round(sent - ctl, 2),
            "보낸 쪽": len(send_ids), "대조군": len(control_ids), "심은 차이 비율": uplift, "꼬리표": VIRTUAL,
            "최소 인원": min_n, "표본 적음": small_sample(len(send_ids), len(control_ids), min_n)}
