"""거래 유지 가치 (11/23 36부 부분 1). 해지 위험 거래처에 붙은 유지형 처방의 기대 효과를 거래 유지 가치로 센다.
설정값 표의 '유지 가치 계산' 스위치가 켜졌을 때만 쓴다. 꺼져 있으면 for_run이 None을 돌려주고 모든 계산이 예전과 같다.

판정 (코드)
- 유지형 액션: 액션 목록의 성과 지표에 '유지형 액션 성과 지표'(기본 '거래 지속 여부')가 있는 액션.
- 해지 위험 거래처: 기준 실행 사슬과 그 실행에 붙은 갱신 실행에서
  1) '유지 가치 대상 소식 종류'(기본 '해지 예고')의 새 소식이 있는 거래처
  2) '유지 가치 위험 상태 포함'이 1이면 갱신 에이전트의 주간 주문 위험 상태가 마지막으로 '위험'인 거래처
  계약 해지 거래처는 이미 처방 대상에서 빠지므로 넣지 않는다. 두 종류에 다 들면 해지 예고를 쓴다.
  회차의 매출 지표 하락만으로는 넣지 않는다(하락 거래처 전체가 들어가면 회복형 계산이 거의 다 유지형으로 바뀜).

거래 유지 가치 (원, 전망 개월 수 합)
- 월 이익 = 계절 보정한 기대 수준(없으면 최근 달) × 마진(이익 보기와 같은 마진 항목)
- 유지 가치 = 월 이익 × 해지 위험 가중(가정값 표 '해지 위험 가중: 종류') × 사업 효과 전망 개월 수
- 범위는 가중의 하한과 상한. 떨어진 몫 계산(매출 회복)과 더하지 않고 이 값으로 바꾼다.
- 순위 공식((기대 효과 × 성공 가능성) ÷ 비용)과 성공 가능성 계산은 그대로.

사업 효과 (impact.compute, 같은 가정)
- 조치하지 않으면: 해지 위험 거래처의 월 값(기대 수준 × 단가 또는 마진) × 해지 위험 가중을 다음 달부터 뺀다.
- 처방 실행 시 기대: 승인된 유지형 처방이 있는 해지 위험 거래처는 뺀 값 × 성공 가능성을 다음 달부터 되돌린다.
  그 거래처의 다른 처방 효과는 세지 않는다(고객 하나에 처방 하나, 두 번 세지 않기).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SWITCH = "유지 가치 계산"
METRIC = ("유지형 액션 성과 지표", "거래 지속 여부")
KINDS = ("유지 가치 대상 소식 종류", "해지 예고")
STATE = ("유지 가치 위험 상태 포함", 1.0)
STATE_KIND = "위험 상태"
WEIGHT_PREFIX = "해지 위험 가중: "
TAG = "거래 유지 가치"
ON_VALUES = ("켜짐", "1", "true", "on", "예")


def _text(th: Any, name: str, default: str) -> str:
    try:
        return str(th.text(name)).strip() if th is not None and name in th else default
    except Exception:  # noqa: BLE001
        return default


def is_on(th: Any) -> bool:
    return _text(th, SWITCH, "꺼짐").lower() in ON_VALUES


def metrics(th: Any) -> tuple[str, ...]:
    return tuple(x.strip() for x in _text(th, *METRIC).split(";") if x.strip())


def kinds(th: Any) -> tuple[str, ...]:
    return tuple(x.strip() for x in _text(th, *KINDS).split(";") if x.strip())


def use_state(th: Any) -> bool:
    from axagent.track.update import th_num

    return th_num(th, STATE) >= 1


def is_retention_action(action: Any, mets: tuple[str, ...]) -> bool:
    kpi = {x.strip() for x in str(getattr(action, "kpi", "") or "").split(";")}
    return bool(kpi & set(mets))


def weight_item(kind: str) -> str:
    return f"{WEIGHT_PREFIX}{kind}"


@dataclass
class Retention:
    """켜진 실행의 판정 재료. risk: 거래처 코드 → {kind, evidence(근거 ID 목록)}."""
    risk: dict[str, dict] = field(default_factory=dict)
    metrics: tuple[str, ...] = ("거래 지속 여부",)
    months: int = 6

    def kind_of(self, code: str) -> str | None:
        r = self.risk.get(str(code))
        return r["kind"] if r else None

    def applies(self, target: Any, action: Any) -> bool:
        return (getattr(target, "kind", "거래처") == "거래처" and str(getattr(target, "target", "")) in self.risk
                and is_retention_action(action, self.metrics))


def from_sources(th: Any, months: int, *, news: list[dict], numbers: list[dict]) -> Retention:
    """news: 새 소식(오래된 순), numbers: 갱신 실행마다의 주간 주문 숫자(오래된 순, 코드 → {state_now})."""
    want = set(kinds(th))
    risk: dict[str, dict] = {}
    stopped = {str(x.get("customer_code")) for x in news if x.get("kind") == "계약 해지"}
    if use_state(th):
        last: dict[str, str] = {}
        for nums in numbers:
            for code, n in (nums or {}).items():
                if n.get("state_now"):
                    last[str(code)] = n["state_now"]
        for code, s in sorted(last.items()):
            if s == "위험":
                risk[code] = {"kind": STATE_KIND, "evidence": ["주간 주문"]}
    for x in news:
        code = str(x.get("customer_code") or "")
        if code and x.get("kind") in want:
            r = risk.get(code)
            if r is None or r["kind"] == STATE_KIND:
                risk[code] = r = {"kind": x["kind"], "evidence": []}
            if x.get("id") and x["id"] not in r["evidence"]:
                r["evidence"].append(x["id"])
    for code in stopped:
        risk.pop(code, None)
    return Retention(risk=risk, metrics=metrics(th), months=months)


def for_run(store: Any, run_id: str, ref: Any, *, extra_news: list[dict] = (), extra_numbers: dict | None = None,
            months: int | None = None) -> Retention | None:
    """스위치가 꺼져 있으면 None. 켜져 있으면 run_id 사슬(자기 포함)의 실행마다 붙은 갱신 실행의 새 소식과 위험 상태.
    extra_*: 지금 돌고 있는 갱신 실행의 것(아직 저장 전)."""
    th = ref.th
    if not is_on(th):
        return None
    from axagent.refdata import K
    from axagent.track.append import chain
    from axagent.track.update import update_runs_for

    news, numbers = [], []
    try:
        runs = chain(store, run_id)
    except Exception:  # noqa: BLE001
        runs = [run_id]
    for s in runs:
        for u in update_runs_for(store, s):
            try:
                if store.get_run(u).get("status") == "failed":
                    continue
            except KeyError:
                continue
            news += list((store.get(u, "update_inputs") or {}).get("news") or [])
            numbers.append(store.get(u, "update_numbers") or {})
    news += list(extra_news or [])
    if extra_numbers:
        numbers.append(extra_numbers)
    m = months if months is not None else ref.th.int(K.OUTLOOK_MONTHS)
    return from_sources(th, m, news=news, numbers=numbers)


def value(t: Any, margin: Any, weight: Any, months: int) -> tuple[float, float, float, float, float, str] | None:
    """(하한, 가운데, 상한, 월 이익, 기준 수량, 기준 이름). 기준 수량이 없으면 None."""
    base, what = (t.expected, "기대 수준") if getattr(t, "expected", None) is not None else (
        (t.current, "최근 달") if getattr(t, "current", None) is not None else (None, ""))
    if base is None:
        return None
    profit = float(base) * margin.value
    k = profit * months / 100
    return k * weight.low, k * weight.value, k * weight.high, profit, float(base), what


def basis(profit: float, base: float, what: str, margin: Any, kind: str, weight: Any, months: int,
          evidence: list[str]) -> str:
    ev = f", {kind} {', '.join(evidence)}" if evidence and kind != STATE_KIND else f", {kind}"
    q = f"{base:,.2f}".rstrip("0").rstrip(".")
    return (f"{TAG} = 월 이익 {profit:,.0f}원({what} {q} × 마진 {margin.value:,.0f}원) × 해지 위험 가중 "
            f"{weight.value:g}%(가정{ev}) × {months}개월")


_PARSE = None


def parse(text: str | None) -> dict | None:
    """basis 글에서 월 이익, 가중, 개월 수를 되읽는다(화면 글용). 유지 가치 글이 아니면 None."""
    import re

    global _PARSE
    if _PARSE is None:
        _PARSE = re.compile(rf"^{TAG} = 월 이익 ([\d,]+)원\(.*?\) × 해지 위험 가중 ([\d.]+)%\(가정, ([^,)]+).*?\) × (\d+)개월$")
    m = _PARSE.match(str(text or ""))
    if not m:
        return None
    return {"profit": float(m.group(1).replace(",", "")), "weight": float(m.group(2)), "kind": m.group(3).strip(),
            "months": int(m.group(4))}


def is_retention_basis(text: str | None) -> bool:
    return str(text or "").startswith(f"{TAG} = ")


def months_of(text: str | None) -> int | None:
    x = parse(text)
    return x["months"] if x else None


def formula_text(basis_text: str | None) -> str:
    """'월 이익 80,000원 × 해지 위험 가중 50%(가정) × 6개월'. 숫자는 basis에 코드가 넣은 값."""
    x = parse(basis_text)
    if not x:
        return ""
    return f"월 이익 {x['profit']:,.0f}원 × 해지 위험 가중 {x['weight']:g}%(가정) × {x['months']}개월"


def effect_text(lo: float, hi: float, basis_text: str) -> str:
    """카드와 승인 ②에 보이는 글. 숫자는 모두 코드가 넣은 값(카드 입력 블록에 그대로 들어가 숫자 검사를 통과)."""
    x = parse(basis_text)
    if not x:
        return f"{TAG} {lo:,.0f}~{hi:,.0f}원(추정)"
    return f"{TAG} {lo:,.0f}~{hi:,.0f}원({x['months']}개월 합, 추정) · {formula_text(basis_text)}"


# --------------------------------------------------------------------------- 사업 효과 입력


def impact_inputs(store: Any, run_id: str, ref: Any) -> dict | None:
    """사업 효과(impact.compute)에 넣는 해지 위험 재료. 꺼져 있거나 해지 위험 거래처가 없으면 None.
    accounts: 코드 → {kind, evidence, q(기대 수준, 없으면 최근 달), table}
    picks: 코드 → {action_id, success_p, source, status}. 승인된 유지형 처방(회차 액션플랜 줄과 승인된 갱신 처방).
    승인 ② 전이면 처방 조합에서 고른 유지형 처방(승인 전 제안)."""
    ret = for_run(store, run_id, ref)
    if ret is None or not ret.risk:
        return None
    from axagent.track import loop

    blind = {b["code"]: b for b in store.get(run_id, "blindspots") or []}
    tg = {t["target"]: t for t in store.get(run_id, "rx_targets") or []}
    accounts = {}
    for code, r in ret.risk.items():
        t, b = tg.get(code) or {}, blind.get(code) or {}
        q = t.get("expected") if t.get("expected") is not None else b.get("metric_expected")
        if q is None:
            q = t.get("current") if t.get("current") is not None else b.get("metric_current")
        accounts[code] = {**r, "q": q, "table": t.get("table") or b.get("metric_table")}
    acts = ref.actions_by_id
    plan = store.get(run_id, "action_plan")
    rows = loop.approved_rx(store, run_id) if plan is not None else [
        {"source": loop.ROUND, "target": p["target"], "action_id": p["action_id"], "numbers": p.get("numbers") or {},
         "cause_codes": p.get("cause_codes") or []}
        for p in store.get(run_id, "prescriptions") or [] if p.get("plan", "AI") == "AI" and p.get("status") == "선택"]
    picks: dict[str, dict] = {}
    for x in rows:
        a = acts.get(x.get("action_id") or "")
        if x["target"] not in accounts or a is None or not is_retention_action(a, ret.metrics):
            continue
        sp = float((x.get("numbers") or {}).get("success_p") or 0.5)
        cur = picks.get(x["target"])
        if cur is None or sp > cur["success_p"]:
            picks[x["target"]] = {"action_id": x["action_id"], "success_p": sp, "source": x.get("source"),
                                  "cause_codes": list(x.get("cause_codes") or []),
                                  "status": "승인" if plan is not None else "승인 전 제안"}
    return {"accounts": accounts, "picks": picks, "months": ret.months}


def account_values(acc: dict, ctype: str, units: Any, view: str, asm: Any) -> dict | None:
    """해지 위험 거래처 하나의 달마다 줄어드는 값과 되돌리는 값(보기 단위). 처방 카드의 월 이익과 같은 수량, 같은 마진."""
    from axagent.decide.prescribe import margin_item

    if acc.get("q") is None or not ctype:
        return None
    item = margin_item(acc.get("table"), "")
    uv = units.get(ctype, item).value(view)
    w = asm.get(weight_item(acc["kind"])) if weight_item(acc["kind"]) in asm.rows else None
    if w is None:
        return None
    v = float(acc["q"]) * uv
    return {"value": v, "loss": v * w.value / 100, "w": w, "item": item}
