"""조사 모드 가상 응답의 11번 문장 모음을 만든다 (설계 A-7). 결과는 docs/assets/study/moment_sentences.csv(고정 파일).

일반적인 연말 사진 이야기를 떠올려 직접 쓴 조각과 문장이다. 원문은 복사하지 않았다.
문장마다 정답 꼬리표(순간, 함께, 나눔). 꼬리표가 없는 측면은 '없음', 새 묶음 후보는 'NEW-PET'.
조각 조합(호응표로 어울리는 것만, 조합마다 표현 둘) + 손으로 쓴 문장(꼬리표가 헷갈리게 쓴 것 포함) + 반려동물 새 묶음 후보 문장.
다시 돌려도 같은 파일이 나온다.

    .venv/bin/python scripts/study_sentences.py
"""

from __future__ import annotations

import csv
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "study" / "moment_sentences.csv"

MOMENT = {
    "M-PARTY": ["송년회 자리에서", "연말 파티 때", "홈파티 하는 날", "연말 모임 끝나기 전에", "망년회 때"],
    "M-XMAS": ["크리스마스에", "크리스마스 이브에", "트리 앞에서", "성탄절 저녁에", "크리스마스 아침에"],
    "M-FAMILY": ["가족 모임 때", "부모님 댁에 모였을 때", "명절처럼 다 모인 날", "집들이 하는 날", "연말 식사 자리에서"],
    "M-TRIP": ["연말 여행 가서", "해돋이 보러 가서", "바다 여행에서", "휴가 떠난 날", "여행지 숙소에서"],
    "M-FAN": ["콘서트 끝나고", "팬미팅 가는 날", "뮤지컬 보고 나서", "연말 공연 때", "팬 행사 줄 서면서"],
}
WITH = {
    "W-FRIEND": ["친구들이랑", "절친이랑", "동창들과", "친구랑", "오랜 친구들과"],
    "W-LOVER": ["남자친구랑", "여자친구랑", "애인이랑", "연인과", "남친이랑"],
    "W-FAMILY": ["아이들이랑", "부모님과", "조카랑", "딸이랑", "엄마랑"],
    "W-WORK": ["팀원들과", "회사 동료들이랑", "직장 사람들과", "동료들과", "팀 사람들이랑"],
    "W-FAN": ["덕메랑", "같은 팬 친구들과", "팬 친구랑", "덕친들이랑", "같은 팬끼리"],
}
SHARE = {
    "S-HAND": ["찍어서 한 장씩 나눠 주고 싶어요", "그 자리에서 나눠 갖고 싶어요", "한 장씩 나눠주면 좋겠어요",
               "찍자마자 나눠 가지고 싶어요", "한 장씩 손에 쥐여 주고 싶어요"],
    "S-DIARY": ["다이어리에 붙여 두고 싶어요", "앨범에 모아 두고 싶어요", "포토카드처럼 꾸며서 스크랩할래요",
                "다이어리 꾸미기에 쓸래요", "앨범 한 장을 채우고 싶어요"],
    "S-SNS": ["인스타에 올리고 싶어요", "SNS 스토리에 올릴 거예요", "찍고 피드에 올리려고요",
              "인스타 스토리에 자랑할래요", "SNS에 같이 올리고 싶어요"],
    "S-GIFT": ["선물에 같이 넣어 주고 싶어요", "편지에 붙여서 선물로 주고 싶어요", "카드에 넣어서 함께 줄래요",
               "선물 상자에 한 장 넣고 싶어요", "편지 쓰면서 사진도 같이 주고 싶어요"],
    "S-WALL": ["벽에 걸어 두고 싶어요", "액자에 넣어 장식할래요", "냉장고에 붙여 둘 거예요",
               "방 벽에 쭉 걸고 싶어요", "작은 액자에 넣어 두고 싶어요"],
}
# 호응표(C-추가9): 함께하는 사람과 어울리는 순간만 잇는다('집들이 하는 날 팬 친구랑'처럼 어긋난 문장을 만들지 않음)
COMPAT = {
    "W-FRIEND": ["M-PARTY", "M-XMAS", "M-TRIP"],
    "W-LOVER": ["M-XMAS", "M-TRIP", "M-PARTY"],
    "W-FAMILY": ["M-FAMILY", "M-XMAS", "M-TRIP"],
    "W-WORK": ["M-PARTY"],
    "W-FAN": ["M-FAN"],
}
# 나누는 방식 중 어울리지 않는 것(동료와 다이어리 꾸미기 등)
SHARE_SKIP = {("W-WORK", "S-DIARY")}
# 순간 조각 중 사람과 겹쳐 어색한 표현은 그 사람과 쓰지 않음(가족 모임 조각은 가족·자녀와만)
MOMENT_ONLY = {"M-FAMILY": ["W-FAMILY"]}
# 손으로 쓴 문장: (글, 순간, 함께, 나눔). 열쇠말이 겹치거나 빠져서 규칙 분류가 틀리기 쉬운 것을 일부러 넣음
HAND = [
    ("올해는 회사 송년회에서 다 같이 찍고 한 장씩 나눠 가지려고요", "M-PARTY", "W-WORK", "S-HAND"),
    ("가족 모임에서 친구처럼 지내는 사촌들이랑 찍어서 앨범에 넣고 싶어요", "M-FAMILY", "W-FAMILY", "S-DIARY"),
    ("크리스마스에 아이가 산타 선물 뜯는 순간을 찍어 두고 싶어요", "M-XMAS", "W-FAMILY", "없음"),
    ("연말에 친구 생일 겸 파티하면서 찍고 바로 선물로 주고 싶어요", "M-PARTY", "W-FRIEND", "S-GIFT"),
    ("새해 첫날 일출 보면서 남편이랑 한 장 남기고 싶어요", "M-TRIP", "W-LOVER", "없음"),
    ("콘서트 가서 덕질 친구들과 찍고 포카처럼 나눠 가질래요", "M-FAN", "W-FAN", "S-HAND"),
    ("팀 회식 때 막내가 찍어서 다들 책상에 붙여 두면 좋겠어요", "M-PARTY", "W-WORK", "S-WALL"),
    ("명절에 할머니 댁 모이면 사진 뽑아서 할머니께 드리고 싶어요", "M-FAMILY", "W-FAMILY", "S-GIFT"),
    ("여자친구랑 크리스마스 데이트하면서 찍고 다이어리에 붙일래요", "M-XMAS", "W-LOVER", "S-DIARY"),
    ("동창회 끝나고 다 같이 찍어서 단톡방 말고 실물로 나누고 싶어요", "M-PARTY", "W-FRIEND", "S-HAND"),
    ("연말 여행에서 찍은 걸 친구 생일 편지에 끼워 주고 싶어요", "M-TRIP", "W-FRIEND", "S-GIFT"),
    ("뮤지컬 끝나고 같이 본 언니랑 찍어서 티켓이랑 같이 보관할래요", "M-FAN", "W-FAN", "S-DIARY"),
    ("트리 꾸미는 날 조카들이랑 찍어서 트리에 걸어 두고 싶어요", "M-XMAS", "W-FAMILY", "S-WALL"),
    ("송년 모임에서 찍어서 인스타에도 올리고 한 장씩도 나눠요", "M-PARTY", "W-FRIEND", "S-SNS"),
    ("연말에 부모님 결혼기념일이라 사진 찍어서 액자로 선물하고 싶어요", "M-FAMILY", "W-FAMILY", "S-GIFT"),
    ("직장 동기들과 연말 파티에서 찍고 각자 하나씩 가져가요", "M-PARTY", "W-WORK", "S-HAND"),
    ("팬미팅 끝나고 사진 꾸며서 다이어리에 붙이는 게 제일 좋아요", "M-FAN", "없음", "S-DIARY"),
    ("바다 보러 가서 혼자라도 한 장 찍어 방에 걸고 싶어요", "M-TRIP", "없음", "S-WALL"),
    ("크리스마스 홈파티에서 친구들 얼굴 찍어서 카드에 넣어 줄래요", "M-XMAS", "W-FRIEND", "S-GIFT"),
    ("연말에는 그냥 친구들이랑 노는 거 찍고 싶어요", "없음", "W-FRIEND", "없음"),
    ("아이 학예회 끝나고 가족끼리 모여 찍어서 냉장고에 붙여요", "M-FAMILY", "W-FAMILY", "S-WALL"),
    ("연인과 여행지에서 찍고 편지랑 같이 선물할 거예요", "M-TRIP", "W-LOVER", "S-GIFT"),
    ("공연 보러 온 팬들끼리 찍어서 SNS에 올려요", "M-FAN", "W-FAN", "S-SNS"),
    ("엄마 생신이 연말이라 가족사진 찍어 선물로 드리고 싶어요", "M-FAMILY", "W-FAMILY", "S-GIFT"),
    ("동료들과 송년회에서 찍어 사무실 벽에 붙여 두려고요", "M-PARTY", "W-WORK", "S-WALL"),
]
# 새 묶음 후보 '반려동물과 찍는 연말' (5~7일차에 8건 쓰임). 기존 순간 열쇠말이 들지 않게 씀
PET = [
    ("우리 강아지한테 산타 모자 씌우고 찍어서 냉장고에 붙이고 싶어요", "NEW-PET", "NEW-PET", "S-WALL"),
    ("고양이랑 연말에 집에서 찍은 사진을 다이어리에 붙일래요", "NEW-PET", "NEW-PET", "S-DIARY"),
    ("반려견이랑 눈 오는 날 산책하면서 한 장 남기고 싶어요", "NEW-PET", "NEW-PET", "없음"),
    ("연말에 반려묘 사진 찍어서 인스타에 올릴래요", "NEW-PET", "NEW-PET", "S-SNS"),
    ("강아지 생일이 연말이라 찍어서 액자에 넣어 두고 싶어요", "NEW-PET", "NEW-PET", "S-WALL"),
    ("우리 집 고양이 연말 사진 찍어서 가족들한테 한 장씩 나눠 줄래요", "NEW-PET", "NEW-PET", "S-HAND"),
    ("반려동물이랑 송구영신 사진 찍어 두고 싶어요", "NEW-PET", "NEW-PET", "없음"),
    ("강아지 옷 입혀서 찍고 앨범에 모으고 싶어요", "NEW-PET", "NEW-PET", "S-DIARY"),
]


def rows() -> list[dict]:
    out, i = [], 0
    for b, w in enumerate(WITH):
        for a, m in enumerate(COMPAT[w]):
            if m in MOMENT_ONLY and w not in MOMENT_ONLY[m]:
                continue
            for c, s in enumerate(SHARE):
                if (w, s) in SHARE_SKIP:
                    continue
                for v in range(2):                                   # 조합마다 표현 둘
                    k = (a + 2 * b + 3 * c + 2 * v) % 5
                    text = f"{MOMENT[m][k]} {WITH[w][(k + b + v) % 5]} {SHARE[s][(k + c + v) % 5]}"
                    i += 1
                    out.append({"문장 ID": f"S{i:03d}", "글": text, "순간": m, "함께": w, "나눔": s, "종류": "조각 조합"})
    for kind, items in (("손으로 씀", HAND), ("새 묶음 후보", PET)):
        for t, m, w, s in items:
            i += 1
            out.append({"문장 ID": f"S{i:03d}", "글": t, "순간": m, "함께": w, "나눔": s, "종류": kind})
    return out


def main() -> None:
    rs = rows()
    with OUT.open("w", encoding="utf-8", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(rs[0]))
        wr.writeheader()
        wr.writerows(rs)
    print(f"{len(rs)}개 문장 → {OUT}")


if __name__ == "__main__":
    main()
