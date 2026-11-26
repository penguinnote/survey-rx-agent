"""링크 열어 보기 (8부 방안 1-10). 주소마다 열어(시간 상한 5초) 상태, 최종 주소, 제목을 남긴다.

- 열림: 200~399
- 자동 확인 안 됨: 401, 403, 429(봇 차단이나 로그인 필요) 또는 최종 주소가 로그인 화면. 따로 보인다
- 열리지 않음: 그 밖(404, 5xx, 시간 초과, 연결 실패). 화면에 내보내지 않는다
요청에는 사용자 정보나 이메일을 넣지 않는다.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from html import unescape

OPEN, UNVERIFIED, BROKEN = "열림", "자동 확인 안 됨", "열리지 않음"
_LOGIN = re.compile(r"/(login|signin|sign-in|accounts/login|auth)(\b|/|\?)", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_DROP = re.compile(r"<(script|style|noscript|nav|header|footer|aside|form)[^>]*>.*?</\1>", re.I | re.S)
_PARA = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
PAGE_TEXT_CAP = 1300
UA = "Mozilla/5.0 (compatible; axagent-linkcheck/1.0)"


def ssl_context():
    """certifi 인증서 묶음으로 확인한다(macOS의 파이썬은 시스템 인증서를 못 찾아 모든 https가 실패했다, 11/22 밤 실제 시험)."""
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover
        return ssl.create_default_context()


def page_text(html: str, cap: int = PAGE_TEXT_CAP) -> str:
    """페이지 본문 일부(17부: 사례를 출처의 실제 글에서만 뽑으려고). 문단(<p>) 글을 앞에서부터, 없으면 태그를 지운 글."""
    body = _DROP.sub(" ", html or "")
    paras = [unescape(re.sub(r"\s+", " ", _TAG.sub(" ", p))).strip() for p in _PARA.findall(body)]
    paras = [p for p in paras if len(p) >= 30]
    text = " ".join(paras) if paras else unescape(re.sub(r"\s+", " ", _TAG.sub(" ", body))).strip()
    return text[:cap]


def check(url: str, timeout: float = 5.0) -> dict:
    out = {"url": url, "status": None, "final_url": url, "title": "", "state": BROKEN, "checked_at": time.strftime("%Y-%m-%d %H:%M")}
    if not re.match(r"https?://", url or ""):
        out["error"] = "http(s) 주소가 아님"
        return out
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
            out["status"] = r.status
            out["final_url"] = r.geturl()
            ctype = (r.headers.get_content_type() or "").lower()
            body = r.read(400_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
            m = _TITLE.search(body)
            out["title"] = unescape(re.sub(r"\s+", " ", m.group(1))).strip()[:200] if m else ""
            if "html" in ctype or "<p" in body[:200_000]:
                out["text"] = page_text(body)
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        out["final_url"] = e.geturl() or url
    except Exception as e:  # 시간 초과, 연결 실패, 인증서 오류
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return out
    st = out["status"] or 0
    if st in (401, 403, 429) or _LOGIN.search(out["final_url"] or ""):
        out["state"] = UNVERIFIED
    elif 200 <= st < 400:
        out["state"] = OPEN
    return out
