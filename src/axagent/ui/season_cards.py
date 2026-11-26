"""분야 화면의 계절 달력과 미리 챙길 곳 (11/23 25부 C)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pandas as pd
import streamlit as st

from axagent.sectors import season as sea
from axagent.ui import theme

C = theme.COLORS


def _cell_color(v: float) -> str:
    """평소 대비 배수: 1보다 크면 진한 청록 쪽, 작으면 연회색 쪽."""
    from axagent.ui.sector_page import _mix

    if v >= 1:
        return _mix("#FFFFFF", C["primary"], min(1.0, (v - 1) / 0.6))
    return _mix("#FFFFFF", "#B9BEC5", min(1.0, (1 - v) / 0.4))


def calendar_html(rows: list[dict[str, Any]], events: dict[int, list[str]], now_m: int, soon: list[int]) -> str:
    th = "padding:4px 6px;font-size:12px;text-align:center;white-space:nowrap"
    head_ev = "".join(f"<th style='{th};font-weight:400;color:{C['sub']};max-width:70px;white-space:normal;line-height:1.2'>"
                      f"{theme.esc(' / '.join(events.get(mm, [])))}</th>" for mm in range(1, 13))
    head_m = "".join(f"<th style='{th};{'background:' + C['map_band'] + ';' if mm == now_m else ''}'>{mm}월"
                     f"{' (지금)' if mm == now_m else ''}</th>" for mm in range(1, 13))
    body = []
    for r in rows:
        tds = []
        for mm in range(1, 13):
            v = r["levels"].get(mm, 1.0)
            col = _cell_color(v)
            peak = mm in soon and v >= sea.PEAK
            border = f"border:3px solid {C['ink']};" if peak else "border:1px solid #FFFFFF;"
            ink = "#FFFFFF" if v >= 1.35 else C["ink"]
            tds.append(f"<td style='{th};background:{col};color:{ink};{border}{'font-weight:700;' if peak else ''}'>{v:.1f}</td>")
        body.append(f"<tr><td style='{th};text-align:left'>{theme.esc(r['industry'])}</td>"
                    f"<td style='{th};color:{C['sub']}'>{theme.esc(r['basis'])}</td>{''.join(tds)}</tr>")
    return (f"<div style='overflow-x:auto'><table style='border-collapse:collapse;width:100%'>"
            f"<tr><th style='{th}'></th><th style='{th}'></th>{head_ev}</tr>"
            f"<tr><th style='{th};text-align:left'>세부 업종</th><th style='{th}'>근거</th>{head_m}</tr>"
            + "".join(body) + "</table></div>")


def render(store: Any, run_id: str, m: dict[str, Any]) -> None:
    from axagent.refdata import load_refdata
    from axagent.sectors import SK

    run = store.get_run(run_id)
    cfg = run["config"]
    today = cfg.get("today") or dt.date.today().isoformat()
    cal = sea.load_calendar(cfg.get("assets_dir"))
    th = load_refdata(cfg.get("assets_dir")).th
    min_m = int(SK.get(th, SK.TIMING_MONTHS))
    soon = sea.upcoming_months(today)
    rows = []
    for i in m["industries"]:
        lv = sea.levels_for(i["name"], m["idx"], cal, min_months=min_m)
        rows.append({"industry": i["name"], **lv})
    with theme.card("sec-season"):
        n_data = sum(1 for r in rows if r["basis"] == sea.DATA)
        theme.card_title("계절 달력", f"칸 = 평소 대비 배수 · 굵은 테두리 = 앞으로 8주 안 성수기({today[:10]} 기준) · "
                         f"근거: 데이터(업종 2년 이상) {n_data}개, 그 밖은 섹터 또는 행사 달력 가정")
        theme.html(calendar_html(rows, sea.events_by_month(cal), int(today[5:7]), soon))
        st.caption("행사 달력(docs/assets/season_calendar.csv)은 가정이다. 출처 칸 '가정, 본선 데이터로 교체'. "
                   "업종 자료가 2년 이상이면 흐름을 뺀 데이터 계절로 바뀐다")
    with theme.card("sec-watch"):
        rows = sea.watch_list(m, store, run_id, today, cal, min_months=min_m, th=th)
        live = [r for r in rows if not r["stopped"]]
        stopped = [r for r in rows if r["stopped"]]
        theme.card_title("미리 챙길 곳", f"앞으로 8주 안 성수기 업종에서 지도에서 빨간 거래처, 공급 원인(C07, C10)이 있는 거래처, "
                         f"작년 대비 하락이 평소 범위 밖인 거래처 {len(live)}곳 · 성수기에 걸린 돈 큰 순")
        if stopped:
            st.markdown(f"거래 멈춤 {len(stopped)}곳: " + ", ".join(f"{r['code']}({r['industry']})" for r in stopped))
        if not live:
            st.caption("해당하는 거래처가 없습니다.")
            return

        def frame(rs):
            return pd.DataFrame([{"거래처": r["name"], "업종": r["industry"], "성수기": f"{r['peak_month']}월(평소의 {r['level']:.1f}배)",
                                  "걸린 돈": (f"{r['stake']:,.0f}원" if r["stake_unit"] == "원" else f"{r['stake']:,.0f}매(출력)"),
                                  "이유": r["why"], "근거": r["basis"],
                                  "상세·방문 브리핑": f"/customer?run={run_id}&code={r['code']}",
                                  "돌파구": f"/breakthrough?run={run_id}"} for r in rs])
        cfg = {"상세·방문 브리핑": st.column_config.LinkColumn("상세·방문 브리핑", display_text="상세 보기"),
               "돌파구": st.column_config.LinkColumn("돌파구", display_text="돌파구")}
        st.dataframe(frame(live[:10]), hide_index=True, width="stretch", column_config=cfg)
        if len(live) > 10:
            with st.expander(f"나머지 {len(live) - 10}곳"):
                st.dataframe(frame(live[10:]), hide_index=True, width="stretch", column_config=cfg)
        st.caption("걸린 돈 = 작년 같은 성수기 달 매출 × 작년 대비 하락폭(기기 업종은 출력 매수로 같은 계산, 금액 있는 곳 뒤). "
                   "방문 브리핑의 '최근 변화'에는 성수기가 8주 안이면 '다가오는 성수기' 한 줄이 코드로 들어간다")
