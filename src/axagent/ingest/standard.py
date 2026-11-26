"""표준 테이블 정의 (M2).

받은 표의 열은 매핑을 거쳐 아래 표준 테이블의 칸으로 옮겨진다. 이후 단계는 표준 테이블만 본다.
칸마다 한글 이름, 필수 여부, 타입, 열 이름 동의어를 둔다. 동의어는 규칙 기반 매핑 제안에 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FieldType = Literal["code", "text", "int", "number", "date", "datetime", "bool", "customer_type", "category"]


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    type: FieldType
    required: bool = False
    synonyms: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class TableSpec:
    name: str
    label: str
    fields: tuple[FieldSpec, ...]
    one_of: tuple[tuple[str, ...], ...] = ()   # 이 중 하나는 있어야 함 (예: 수량 또는 금액)
    note: str = ""

    def field(self, name: str) -> FieldSpec:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"{self.name}에 {name} 칸이 없습니다")

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    @property
    def required(self) -> list[str]:
        return [f.name for f in self.fields if f.required]


_CUSTOMER_CODE = FieldSpec(
    "customer_code", "고객 코드", "code", True,
    ("고객코드", "고객번호", "고객id", "customerid", "customercode", "customer", "거래처코드", "거래처번호", "거래처id",
     "매장코드", "매장id", "회원번호", "회원id", "accountid", "accountcode", "코드", "설치거래처", "설치처",
     # 흔한 영어 이름(11/21 나, Olist에서 사람이 지정해야 했음)
     "seller", "sellerid", "vendor", "vendorid", "merchant", "merchantid", "store", "storeid", "shop", "shopid",
     "partner", "partnerid", "client", "clientid", "account", "dealer", "dealerid",
     # 회사 파일에 흔한 이름(11/22 밤 11부 낯선 파일 시험)
     "대리점코드", "대리점번호", "대리점id", "사진관코드", "사진관번호", "사진관id", "거래처", "대리점", "사진관"),
    "상호 열을 고객 코드로 쓰면 가명 ID로 바뀐다",
)
_CUSTOMER_TYPE = FieldSpec(
    "customer_type", "고객 유형", "customer_type", False,
    ("고객유형", "고객구분", "고객분류", "유형", "구분", "세그먼트", "segment", "customertype", "거래처유형", "거래처구분",
     "업태", "업종"),
    "개인 고객, 기업과 제휴처, 키오스크와 사진관 중 하나. 열이 없으면 확인 때 상수로 지정",
)
_REGION = FieldSpec("region", "지역", "category", False, ("지역", "시군구", "시도", "권역", "region", "area", "지점지역",
                                                       "state", "city", "province", "district", "territory"))
_DEVICE_ID_SYNONYMS = ("기기id", "기기번호", "기기코드", "장비id", "장비번호", "키오스크id", "deviceid", "device", "시리얼",
                       "미니랩id", "미니랩번호", "미니랩코드", "미니랩", "프린터id", "프린터번호")

RESPONSES = TableSpec("responses", "응답", (
    FieldSpec("customer_code", "고객 코드", "code", False, _CUSTOMER_CODE.synonyms,
              "익명 설문이면 비워 둔다. 연결률은 0%가 된다"),
    FieldSpec("respondent_id", "응답자 ID", "code", False,
              ("응답자id", "응답자번호", "응답id", "응답번호", "respondentid", "responseid"),
              "고객 코드가 없을 때 응답자를 세는 데 쓴다"),
    _CUSTOMER_TYPE,
    FieldSpec("round", "회차", "text", True, ("회차", "차수", "조사회차", "round", "wave", "설문회차", "라운드", "분기", "조사분기",
                                             "quarter")),
    FieldSpec("question_id", "문항 ID", "text", True,
              ("문항id", "문항번호", "문항", "질문", "질문id", "questionid", "question", "qid", "항목")),
    FieldSpec("question_version", "문항 버전", "text", False, ("문항버전", "설문버전", "버전", "version")),
    FieldSpec("answer", "응답", "text", True, ("응답", "응답내용", "답변", "답", "응답값", "answer", "response", "value", "점수",
                                              "평점", "score", "rating")),
    FieldSpec("channel", "채널", "category", False, ("채널", "응답채널", "수집경로", "경로", "channel", "source"),
              "링크, 박스 QR, 키오스크 QR, 방문, 대화형 중 하나로 정리한다"),
    FieldSpec("route", "응답 경로", "category", False, ("응답경로", "응답방식", "route", "via"),
              "현장 응답 화면에서 받은 응답의 경로(현장, QR, 링크). 채널과 따로 남긴다"),
    FieldSpec("option_order", "선택지 순서", "text", False, ("선택지순서", "보기순서", "optionorder"),
              "현장 응답 화면이 응답자에게 보인 선택지 순서(원인 문항은 응답자마다 섞음)"),
    _REGION,
    FieldSpec("device_id", "기기 ID", "code", False, _DEVICE_ID_SYNONYMS,
              "키오스크 QR 응답의 지역을 기기 설치 위치로 정하는 데 쓴다"),
    FieldSpec("duration_sec", "응답 소요 시간(초)", "number", False,
              ("소요시간", "응답소요시간", "소요초", "응답소요초", "소요시간초", "duration", "durationsec", "elapsed",
               "elapsedsec", "timetaken"),
              "너무 빨리 끝낸 응답을 거르는 데 쓴다"),
    FieldSpec("responded_at", "응답 시각", "datetime", False,
              ("응답시각", "응답일시", "응답일", "응답일자", "제출일시", "제출시각", "작성일", "respondedat", "submittedat", "timestamp",
               "date", "created", "createdat", "creation", "creationdate", "submitted", "answeredat", "reviewdate")),
    FieldSpec("sent_at", "발송 시각", "datetime", False,
              ("발송시각", "발송일시", "발송일", "발송일자", "sentat", "senddate"),
              "없으면 응답 지연을 회차 시작일부터 잰다"),
), note="가로형(문항 하나가 열 하나) 설문은 문항 열을 지정하면 세로형으로 바뀐다")

ORDERS = TableSpec("orders", "주문", (
    _CUSTOMER_CODE,
    FieldSpec("order_date", "주문일", "date", True,
              ("주문일", "주문일자", "주문일시", "거래일", "거래일자", "일자", "날짜", "기간", "월", "orderdate", "date", "period",
               "판매일", "판매일자", "주문월", "판매월", "발주일", "발주일자", "출고일", "출고일자", "매출일",
               "created", "createdat", "ordered", "orderedat", "purchased", "purchasedate", "invoicedate", "transactiondate")),
    FieldSpec("item", "주문 품목", "category", False,
              ("품목", "품목명", "제품", "제품명", "상품", "상품명", "item", "product", "sku", "productid", "category", "모델",
               "모델명", "규격", "인화지규격", "필름종류"),
              "필름(L1)과 인화(L2)를 나누는 데 쓴다"),
    FieldSpec("quantity", "수량", "number", False, ("수량", "주문수량", "판매수량", "qty", "quantity", "개수", "units", "판매대수",
                                                  "대수", "권수", "포토북권수", "박스", "박스수", "발주수량", "출고수량")),
    FieldSpec("amount", "금액", "number", False, ("금액", "주문금액", "매출", "매출액", "판매금액", "공급가액", "합계금액",
                                                "결제금액", "amount", "sales", "revenue", "price", "total", "subtotal",
                                                "payment", "paymentvalue", "gmv", "amt")),
), one_of=(("quantity", "amount"),))

DEVICES = TableSpec("devices", "기기 기록", (
    FieldSpec("device_id", "기기 ID", "code", True, _DEVICE_ID_SYNONYMS),
    FieldSpec("customer_code", "고객 코드", "code", False, _CUSTOMER_CODE.synonyms, _CUSTOMER_CODE.note),
    FieldSpec("location", "설치 위치", "text", False, ("설치위치", "위치", "설치장소", "location", "site")),
    FieldSpec("period", "기간", "date", True, ("기간", "월", "일자", "날짜", "집계월", "period", "date", "month")),
    FieldSpec("prints", "출력 매수", "number", True, ("출력매수", "출력량", "출력수", "인화매수", "매수", "prints", "printcount", "count",
                                                         "출력장수", "인쇄매수")),
), note="키오스크와 사진관의 매출 지표")

DEVICE_LINKS = TableSpec("device_links", "기기와 거래처 연결", (
    FieldSpec("device_id", "기기 ID", "code", True, DEVICES.fields[0].synonyms),
    FieldSpec("customer_code", "고객 코드", "code", True, _CUSTOMER_CODE.synonyms, _CUSTOMER_CODE.note),
), note="기기 기록에 고객 코드가 없을 때 기기와 거래처를 잇는다. 이 표도 없으면 기기 기록은 연결 불가")

SALES_MEMOS = TableSpec("sales_memos", "영업 메모", (
    _CUSTOMER_CODE,
    FieldSpec("memo_date", "날짜", "date", False, ("방문일", "방문일자", "작성일", "날짜", "일자", "date", "created", "visitdate")),
    FieldSpec("content", "내용", "text", True, ("내용", "메모", "영업메모", "방문메모", "상담내용", "memo", "note", "content",
                                               "comment", "notes", "description")),
))

CONSENT = TableSpec("consent", "수신 동의", (
    _CUSTOMER_CODE,
    FieldSpec("consent", "동의 여부", "bool", True,
              ("수신동의", "동의여부", "동의", "마케팅동의", "마케팅수신동의", "consent", "optin")),
), note="동의 규칙은 개인 고객에게만 적용한다")

CUSTOMERS = TableSpec("customers", "고객 기본 정보", (
    _CUSTOMER_CODE,
    _CUSTOMER_TYPE,
    _REGION,
    FieldSpec("size", "규모", "category", False, ("규모", "등급", "매출규모", "사업규모", "size", "tier", "grade")),
), note="등급 값과 상권 구성에 쓴다")

QUESTION_BANK = TableSpec("question_bank", "선택지 코드표", (
    FieldSpec("survey", "설문 ID", "text", False, ("설문id", "설문", "surveyid", "설문명")),
    FieldSpec("question_id", "문항 번호", "text", True, ("문항번호", "문항id", "qid", "questionid", "질문번호")),
    FieldSpec("text", "문구", "text", False, ("문구", "문항문구", "질문")),
    FieldSpec("qtype", "응답 유형", "category", False, ("응답유형", "문항유형", "qtype", "질문형식")),
    FieldSpec("option", "선택지", "text", True, ("선택지", "보기", "option", "choice")),
    FieldSpec("cause_codes", "원인 코드", "text", False, ("원인코드", "연결원인코드", "선택지원인코드", "causecode", "causecodes", "연결원인"),
              "선택지에 연결된 원인 코드. 기타나 모르겠음은 비어 있다"),
    FieldSpec("fact_code", "사실 원인 코드", "text", False, ("사실원인코드", "factcode"),
              "가설 문항(사실이나 정도)이 재는 원인. 답의 숫자를 그 원인 처방 카드의 근거 숫자로 쓴다"),
), note="승인 ① 뒤 설문 내보내기가 함께 쓰는 '다음회차_선택지코드.csv'. 다음 회차 응답에서 고른 선택지를 원인 코드로 바로 바꾼다")

TABLES: dict[str, TableSpec] = {t.name: t for t in (RESPONSES, ORDERS, DEVICES, DEVICE_LINKS, SALES_MEMOS, CONSENT, CUSTOMERS,
                                                    QUESTION_BANK)}


def describe_for_llm() -> str:
    """LLM에 보내는 표준 테이블 설명."""
    lines = []
    for t in TABLES.values():
        lines.append(f"[{t.name}] {t.label}" + (f" - {t.note}" if t.note else ""))
        for f in t.fields:
            req = "필수" if f.required else "선택"
            lines.append(f"  - {f.name} ({f.label}, {f.type}, {req})" + (f": {f.note}" if f.note else ""))
        for group in t.one_of:
            lines.append(f"  * {', '.join(group)} 중 하나는 있어야 함")
    return "\n".join(lines)

