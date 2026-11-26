"""겹침 검사(C-추가25 G-1). 담당자 화면의 모든 페이지, 역할 셋, 회차 둘, 근거 서랍 대화창, 읽는 법 상자를 펼친 상태를
1920×1080과 1470×956에서 열어, 보이는 글자·버튼·칩·입력칸·차트 상자가 서로 겹치는 쌍과 자기 패널 밖으로 나간 요소를 낸다.
부모와 자식 관계는 뺀다. 차트(svg, canvas) 안쪽 요소는 차트 하나로 본다.

    .venv/bin/python scripts/overlap_check.py [--port 8501] [--out ~/dev/ax-reports/캡처_3회차/G00_겹침검사.txt]
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

JS = r"""
() => {
  const dlg0 = document.querySelector('[role="dialog"]');
  const main = dlg0 || document.querySelector('[data-testid="stMain"]') || document.body;   // 대화창이 열리면 대화창 안만
  const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0.05; };
  const els = [];
  const charts = [...main.querySelectorAll('[data-testid="stVegaLiteChart"], [data-testid="stArrowVegaLiteChart"]')];
  charts.forEach(c => { if (vis(c)) els.push(c); });
  const inChart = e => charts.some(c => c.contains(e));
  const skip = e => (e.tagName === 'INPUT' && ['radio', 'checkbox', 'range'].includes(e.type))
    || (e.closest('details:not([open])') && !e.closest('summary'))      // 접힌 접힘 안(보이지 않음)
    || (e.tagName === 'INPUT' && e.getBoundingClientRect().left < 0)
    || /keyboard_arrow|expand_more|close/.test((e.innerText || '').trim()) && e.tagName === 'SPAN'
    || (!['BUTTON','INPUT','TEXTAREA'].includes(e.tagName) && !(e.innerText || '').trim());
  main.querySelectorAll('button, input, textarea, [data-baseweb="tag"], .dsh-chip, span, p, h1, h2, h3, h4, label').forEach(e => {
    if (inChart(e) || !vis(e) || skip(e)) return;
    const own = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (own || ['BUTTON','INPUT','TEXTAREA'].includes(e.tagName) || e.classList.contains('dsh-chip')) els.push(e);
  });
  const dlg = null;
  if (dlg) dlg.querySelectorAll('button, input, span, p, svg').forEach(e => { if (vis(e) && !els.includes(e)) {
    const own = e.tagName === 'svg' || [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) || ['BUTTON','INPUT'].includes(e.tagName);
    if (own) els.push(e); } });
  const box = e => { const r = e.getBoundingClientRect(); return {x0: r.left, y0: r.top, x1: r.right, y1: r.bottom}; };
  const name = e => (e.tagName + ' ' + (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 24)).replace(/\s+/g, ' ');
  const out = [];
  for (let i = 0; i < els.length; i++) for (let j = i + 1; j < els.length; j++) {
    const a = els[i], b = els[j];
    if (a.contains(b) || b.contains(a)) continue;
    const A = box(a), B = box(b);
    const w = Math.min(A.x1, B.x1) - Math.max(A.x0, B.x0), h = Math.min(A.y1, B.y1) - Math.max(A.y0, B.y0);
    if (w > 2 && h > 2) out.push('겹침 · ' + name(a) + ' ↔ ' + name(b) + ` (${Math.round(w)}×${Math.round(h)})`);
  }
  const panels = [...main.querySelectorAll('[data-testid="stVerticalBlockBorderWrapper"]')].filter(p => getComputedStyle(p).borderStyle !== 'none');
  els.forEach(e => { const p = panels.filter(p => p.contains(e)).pop(); if (!p) return; const E = box(e), P = box(p);
    if (E.x0 < P.x0 - 2 || E.x1 > P.x1 + 2 || E.y1 > P.y1 + 2) out.push('패널 밖 · ' + name(e)); });
  return [...new Set(out)];
}
"""


def main(argv: list[str] | None = None) -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8501)
    ap.add_argument("--out", default=str(Path.home() / "dev" / "ax-reports" / "캡처_3회차" / "G00_겹침검사.txt"))
    a = ap.parse_args(argv)
    base = f"http://127.0.0.1:{a.port}"
    lines, total = [], 0
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome")
        for w, h in ((1920, 1080), (1470, 956)):
            pg = b.new_page(viewport={"width": w, "height": h})

            def check(label: str) -> None:
                nonlocal total
                time.sleep(1.5)
                found = pg.evaluate(JS)
                total += len(found)
                lines.append(f"[{w}×{h}] {label} · {len(found)}건")
                lines.extend(f"  {x}" for x in found)

            pg.goto(f"{base}/")                         # C-추가26 H-7·H-8: 홈, 그래프 세 개 각각
            time.sleep(8)
            for j in range(3):
                pg.locator(f"[class*='st-key-hm_dot_{j}'] button").first.click()
                time.sleep(3)
                check(f"home 그래프 {j + 1}")
            for path in ("study-setup", "study-draft", "study-responses", "study-plans", "study-kpi", "feedback-test", "study-inbox"):
                pg.goto(f"{base}/{path}")
                time.sleep(8)
                check(path)
            pg.goto(f"{base}/study-report")
            time.sleep(10)
            for stage in ("캠페인 전", "캠페인 후"):
                pg.get_by_text(stage, exact=True).first.click()
                time.sleep(4)
                for role in ("브랜드 마케팅", "영업", "MD"):
                    pg.get_by_text(role, exact=True).first.click()
                    time.sleep(5)
                    check(f"study-report {stage} {role}")
            pg.get_by_text("브랜드 마케팅", exact=True).first.click()
            time.sleep(4)
            for btn in pg.locator("[class*='st-key-how_'] button").all()[:3]:
                btn.click()
                time.sleep(3)
            check("study-report 읽는 법 펼침")
            cell = pg.locator("[class*='st-key-cell_'] button").first
            cell.click()
            time.sleep(5)
            check("study-report 근거 서랍")
            pg.close()
        b.close()
    text = f"겹침 검사 · 합계 {total}건\n" + "\n".join(lines) + "\n"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(text, encoding="utf-8")
    print(text[:4000])
    return 0 if total == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
