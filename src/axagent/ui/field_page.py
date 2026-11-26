"""현장 응답 운영 (11/20). 담당자 화면(이 컴퓨터에서만)에서 응답 화면 주소와 시연용 QR을 띄우고, 받은 응답을 내려받는다.

응답 화면은 `axagent respond`로 따로 연다. 기본은 이 컴퓨터(127.0.0.1)에서만 열린다. 태블릿이나 휴대폰에서 열려면
`axagent respond --lan`으로 띄우고 아래 주소의 앞부분을 이 컴퓨터의 내부망 주소로 바꾼다.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axagent.ingest import field
from axagent.ui import data, qr, shell

DEFAULT_BASE = "http://127.0.0.1:8502"


def render() -> None:
    store = data.open_store()
    rid = shell.header(store, "현장 응답", screen="field")
    st.caption("승인 ①을 거친 다음 회차 설문을 이 컴퓨터의 웹 화면으로 받습니다. 영업 담당이 태블릿으로 진행하거나(현장), "
               "매장 사장이 QR을 찍어 직접 답합니다(QR). 응답은 응답 표와 같은 칸에 응답 경로를 더해 저장합니다.")
    if not rid or not store.get(rid, "field_access"):
        st.info("승인 ①이 끝난 실행이 없습니다. 승인함에서 다음 회차 설문 배포를 승인하면 여기에 나타납니다." if not rid else
                "이 실행은 아직 승인 ①(다음 회차 설문 배포) 전입니다. 위에서 다른 실행을 고르세요.")
        return
    access = store.get(rid, "field_access")
    exp = store.get(rid, "survey_export") or {}
    rv = data.revealer(store, rid)

    st.markdown("**설문 파일 (회사 설문 도구에 올리는 용도, 개인정보 없음)**")
    rows = exp.get("rows") or []
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    from axagent.decide import survey_export as sx

    c1, c2, c3 = st.columns(3)
    c1.download_button("엑셀 내려받기", sx.to_xlsx(rows), file_name=f"{rid}_다음회차_설문.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="sv_xlsx")
    c2.download_button("CSV 내려받기", sx.to_csv(rows).encode("utf-8-sig"), file_name=f"{rid}_다음회차_설문.csv",
                       mime="text/csv", key="sv_csv")
    bank = exp.get("bank") or sx.bank_rows(store.get(rid, "questionnaire") or [], rid)
    c3.download_button("선택지 코드표 (내부용)", sx.to_csv(bank, sx.BANK_COLS).encode("utf-8-sig"),
                       file_name=f"{rid}_다음회차_선택지코드.csv", mime="text/csv", key="sv_bank",
                       help="다음 회차 응답과 함께 올리면 고른 선택지를 원인 코드로 바로 바꿉니다. 설문 도구에는 올리지 않습니다")
    for n in exp.get("notes") or []:
        st.warning(n)

    st.markdown("**응답 화면 주소**")
    base = st.text_input("응답 화면 주소 앞부분", value=st.session_state.get("field_base", DEFAULT_BASE), key="field_base",
                         help="`axagent respond`가 연 주소. 태블릿과 휴대폰에서는 `--lan`으로 띄우고 이 컴퓨터의 내부망 주소로 바꿉니다")
    if "127.0.0.1" in base or "localhost" in base:
        st.caption("지금 주소는 이 컴퓨터에서만 열립니다. 시연에서 다른 기기로 찍으려면 `axagent respond --lan`으로 띄우고 "
                   "주소를 내부망 주소(예: http://192.168.0.10:8502)로 바꾸세요.")
    accounts = [(k, v) for k, v in access["keys"].items() if v["type"] in field.ACCOUNT_TYPES]
    left, right = st.columns(2)
    with left:
        st.markdown("**현장 (담당자 태블릿)**")
        u = field.url(base, rid, field_key=access["field_key"])
        st.image(qr.png(u, scale=5), caption="담당자 태블릿으로 찍거나 주소를 엽니다", width=220)
        st.code(u, language=None)
    with right:
        st.markdown("**시연용 QR (매장 사장이 직접 응답)**")
        if accounts:
            pick = st.selectbox("거래처", accounts, format_func=lambda kv: f"{rv.customer(kv[1]['code'], kv[1]['type'])}",
                                key="field_qr_account")
            u = field.url(base, rid, key=pick[0], route=field.QR)
            st.image(qr.png(u, scale=5), caption="매장에 붙이거나 영수증에 찍는 QR. 주소에 이름과 코드는 없습니다", width=220)
            st.code(u, language=None)
    with st.expander(f"고객별 응답 주소 {len(access['keys'])}개 (QR 인쇄나 링크 발송용)"):
        st.dataframe(pd.DataFrame([{"고객": rv.customer(v["code"], v["type"]), "유형": v["type"],
                                    "QR 주소": field.url(base, rid, key=k, route=field.QR),
                                    "링크 주소": field.url(base, rid, key=k, route=field.LINK)}
                                   for k, v in access["keys"].items()]), hide_index=True, width="stretch")
        st.caption("개인 고객은 수신 동의 고객만 주소를 만듭니다.")

    st.markdown("**받은 응답**")
    got = field.all_rows(store, rid)
    if not got:
        st.caption("아직 받은 응답이 없습니다.")
    else:
        df = pd.DataFrame(got)
        st.caption("응답 경로별 제출: " + ", ".join(f"{r} {df[df['route'] == r]['customer_code'].nunique()}곳"
                                              for r in field.ROUTES if (df["route"] == r).any()))
        st.dataframe(df.rename(columns=field.RESP_COLS), hide_index=True, width="stretch")
        st.download_button("응답 내려받기 (응답 표 형식 CSV)", field.to_csv(got).encode("utf-8-sig"),
                           file_name=f"{rid}_현장응답.csv", mime="text/csv", key="field_dl")
    if st.button("새로고침", key="field_refresh"):
        st.rerun()
