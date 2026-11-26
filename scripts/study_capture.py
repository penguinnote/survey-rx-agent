"""조사 모드 화면 캡처와 견본 PDF (본선 지시문 C-추가7). 실제 모델을 부르지 않는다(시연 고정본 응답 캐시, 키 없이).

- 조사 모드 시연 고정본의 작업본을 복사한 DB로 담당자 화면과 응답 화면을 띄우고 playwright(시스템 Chrome)로 1920×1080, 배율 2 캡처.
  응답 화면은 휴대폰 크기(390×844, 배율 2).
- 기본 판은 참고 자료 파일을 끄고(참고 값 없음) ~/dev/ax-reports/캡처/에. 참고 자료 회색 줄이 보이는 판은 캡처_참고자료포함/에 따로.
- 견본 PDF: 브랜딩, 영업, MD 보고서와 캠페인 브리프 한 건(참고 자료 끈 판) → ~/dev/ax-reports/견본PDF/.

    .venv/bin/python scripts/study_capture.py [--out ~/dev/ax-reports] [--only pdf|shots]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
WORK = ROOT / "data" / "runs" / "study_demo.sqlite"
NO_REF = "/nonexistent/study_reference.json"


def prepare(db: Path) -> str:
    """캡처용 DB: 작업본 복사 + 1위 안 채택(⑥ KPI 계획과 잠긴 판정 기준이 보이게). LLM은 캐시만(키 없이)."""
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ["AX_STUDY_LLM"] = "cache"
    os.environ["AX_STUDY_REFERENCE"] = NO_REF
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(db) + suffix)
        if f.exists():
            f.unlink()
    shutil.copyfile(WORK, db)
    from axagent.state.store import Store
    from axagent.study import aggregate as G
    from axagent.study import ai
    from axagent.study import demo as D
    from axagent.study import plans as P
    from axagent.study import report as Rp
    from axagent.study.store import StudyStore

    ss = StudyStore(Store(db))
    sid = D.STUDY_ID
    cfg = ss.get(sid)["config"]
    llm = ai.study_llm(db, "cache")
    m = G.run(ss, sid, store_result=False, llm=llm)
    m["business"] = cfg["business"]
    rep = Rp.build(m, cfg, llm=llm)
    plans = P.sort_plans(P.filter_plans(P.combine(m, rep, cfg, over={}), budget=cfg["budget"]), "근거 강도")
    if not P.decisions(ss, sid):
        P.decide(ss, sid, plans[0], "채택", by="브랜딩 마케터(견본)", reason="근거 강도 1위, 측정 비용 포함 예산 안")
        P.decide(ss, sid, plans[1], "보류", by="브랜딩 마케터(견본)", reason="같은 타깃에 비용이 큼", recheck="다음 주 상기율과 참여 반응")
    return sid


def pdfs(db: Path, out: Path) -> list[Path]:
    from axagent.state.store import Store
    from axagent.study import ai
    from axagent.study import demo as D
    from axagent.study import pdf as PDF
    from axagent.study import plans as P
    from axagent.study.store import StudyStore

    ss = StudyStore(Store(db))
    llm = ai.study_llm(db, "cache")
    out.mkdir(parents=True, exist_ok=True)
    files = []
    mode = next((f"고정본 v{h['version']}" for h in ss.history(D.STUDY_ID, "report")[-1:]), "진행 중")
    for role in ("브랜딩", "영업", "MD"):
        p = out / f"견본_{role}_보고서.pdf"
        p.write_bytes(PDF.report_pdf(ss, D.STUDY_ID, role=role, mode=mode, llm=llm))
        files.append(p)
    pid = next(d["pid"] for d in P.decisions(ss, D.STUDY_ID).values() if d["decision"] in ("채택", "수정 후 채택"))
    p = out / f"견본_캠페인브리프_{pid}.pdf"
    p.write_bytes(PDF.brief_pdf(ss, D.STUDY_ID, pid, llm=llm))
    files.append(p)
    return files


def serve(db: Path, port: int, rport: int, ref: str) -> list[subprocess.Popen]:
    env = {**os.environ, "AX_DB_PATH": str(db), "AX_STUDY_LLM": "cache", "AX_STUDY_REFERENCE": ref,
           "AX_RESPOND_BASE": f"http://127.0.0.1:{rport}", "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"}
    env.pop("OPENAI_API_KEY", None)
    procs = []
    for p, app in ((port, "app.py"), (rport, "respond.py")):
        procs.append(subprocess.Popen([sys.executable, "-m", "streamlit", "run", str(ROOT / "src/axagent/ui" / app), "--server.port", str(p),
                                       "--server.headless", "true", "--browser.gatherUsageStats", "false", "--server.address", "127.0.0.1",
                                       "--client.toolbarMode", "minimal", "--global.developmentMode", "false"],
                                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True))
    for p in (port, rport):
        end = time.time() + 60
        while time.time() < end:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{p}/_stcore/health", timeout=2):
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
    return procs


def settle(page, extra: float = 1.2) -> None:
    page.wait_for_timeout(800)
    for _ in range(120):
        w = page.locator('[data-testid="stStatusWidget"]')
        if not w.count() or not w.first.is_visible():
            break
        page.wait_for_timeout(250)
    page.wait_for_timeout(int(extra * 1000))


def scroll_to(page, text: str) -> None:
    loc = page.get_by_text(text, exact=False).first
    loc.scroll_into_view_if_needed()
    page.evaluate("(el) => el.scrollIntoView({block: 'start'})", loc.element_handle())
    page.wait_for_timeout(600)


def shots(db: Path, sid: str, out: Path, ref_out: Path, port: int = 8711, rport: int = 8712) -> list[Path]:
    from playwright.sync_api import sync_playwright

    from axagent.state.store import Store
    from axagent.study import survey as S
    from axagent.study.store import StudyStore

    out.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    procs = serve(db, port, rport, NO_REF)
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="chrome", headless=True)
            pg = br.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)

            def snap(name: str) -> None:
                p = out / f"{name}.png"
                pg.screenshot(path=str(p))
                files.append(p)

            pg.goto(f"{base}/")
            settle(pg)
            snap("01_조사설정")
            pg.goto(f"{base}/study-draft")
            settle(pg)
            scroll_to(pg, "검사 · 막는 것")
            snap("02_설문초안_잠금과검사")
            v = StudyStore(Store(db)).latest_version(sid, published=True)
            url = S.respond_url(sid, v["version"], "자사몰", v["access"]["keys"]["자사몰"], f"http://127.0.0.1:{rport}")
            ph = br.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            ph.goto(url)
            settle(ph)
            ph.get_by_role("button", name="시작").click()
            settle(ph)
            p = out / "03_응답화면_1번문항.png"
            ph.screenshot(path=str(p))
            files.append(p)
            ph.close()
            pg.goto(f"{base}/study-report")
            settle(pg, 2.5)
            snap("04_보고서_요약카드")
            scroll_to(pg, "2. 누가 새로 쓸까")
            snap("05_보고서_고객군지도")
            pg.goto(f"{base}/study-report")
            settle(pg, 2)
            pg.get_by_role("button", name="근거").first.click()
            settle(pg, 2)
            snap("06_보고서_근거창")
            scroll_to(pg, "1. 지금 무엇을 떠올리나")
            snap("07_보고서_접점별상기율")
            pg.goto(f"{base}/study-plans")
            settle(pg, 2.5)
            snap("08_실행안_후속질문카드")
            pg.get_by_role("tab", name="실행안 비교와 결정").click()
            settle(pg, 2)
            scroll_to(pg, "조건에 맞는 안")
            snap("09_실행안_비교표")
            pg.get_by_role("tab", name="내 아이디어 넣기").click()
            settle(pg)
            pg.get_by_role("button", name="예시 아이디어 넣기").click()
            settle(pg)
            pg.get_by_role("button", name="정리하기").click()
            settle(pg, 3)
            scroll_to(pg, "피드백")
            snap("10_내아이디어_피드백카드")
            opt = pg.locator('[data-testid="stRadio"] label').filter(has_text="상자").first
            opt.click()
            settle(pg)
            pg.get_by_role("button", name="답하고 다음 버전").click()
            settle(pg, 3)
            scroll_to(pg, "정리 결과")
            snap("11_내아이디어_2버전과시계")
            pg.goto(f"{base}/study-kpi")
            settle(pg, 2)
            snap("12_실행후지표_KPI잠금")
            br.close()
    finally:
        for p in procs:
            p.terminate()
    # 참고 자료 회색 줄이 보이는 판(따로 표시한 폴더, 제출 폴더에는 넣지 않음)
    real_ref = ROOT / "data" / "study_reference.json"
    if real_ref.exists():
        ref_out.mkdir(parents=True, exist_ok=True)
        procs = serve(db, port + 10, rport + 10, str(real_ref))
        try:
            with sync_playwright() as pw:
                br = pw.chromium.launch(channel="chrome", headless=True)
                pg = br.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)
                pg.goto(f"http://127.0.0.1:{port + 10}/study-report")
                settle(pg, 2.5)
                scroll_to(pg, "1. 지금 무엇을 떠올리나")
                p = ref_out / "07_보고서_접점별상기율_참고자료포함.png"
                pg.screenshot(path=str(p))
                files.append(p)
                br.close()
        finally:
            for p in procs:
                p.terminate()
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(Path.home() / "dev" / "ax-reports"))
    ap.add_argument("--only", choices=["pdf", "shots"], default=None)
    a = ap.parse_args(argv)
    out = Path(a.out).expanduser()
    db = ROOT / "data" / "runs" / "study_capture.sqlite"
    sid = prepare(db)
    made = []
    if a.only in (None, "pdf"):
        made += pdfs(db, out / "견본PDF")
    if a.only in (None, "shots"):
        made += shots(db, sid, out / "캡처", out / "캡처_참고자료포함")
    for f in made:
        print(f"{f} · {f.stat().st_size / 1e3:.0f}KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
