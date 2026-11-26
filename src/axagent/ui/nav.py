"""화면 사이 이동. app.py가 만든 페이지를 여기 두고, 다른 화면이 링크를 걸 때 쓴다(함수 페이지는 page_link에 페이지 객체가 필요)."""

from __future__ import annotations

from typing import Any

PAGES: dict[str, Any] = {}


def link(key: str, label: str, *, icon: str | None = None) -> None:
    import streamlit as st

    page = PAGES.get(key)
    if page is not None:
        st.page_link(page, label=label, icon=icon)
    else:                                   # 화면 하나만 따로 띄운 시험 등
        st.caption(label)
