# axagent

설문으로 고객을 읽고 매출을 늘릴 실행안을 제안하는 AI 에이전트의 공개 시연판입니다. 모든 자료는 시연용 가상 자료와 가정 값입니다. 두 가지 모드가 있습니다.

- **조사 모드(인스탁스 연말 캠페인 시연)**: 설문 초안 → 응답(QR) → 주간 보고서와 근거 → 안건화와 회의안 → 판정까지 담당자를 돕습니다. 아래 첫 절.
- **거래처 모드**: 설문 응답과 주문·출력 기록을 읽어 거래처마다 다음 행동과 처방을 제안합니다. '거래처 모드' 절.

# 조사 모드

담당자(브랜드 마케팅, 영업, MD)의 아침 확인부터 응답 확인, 근거 판단, 회의 자료 준비, 캠페인 판정까지 한 흐름으로 돕습니다. 숫자는 모두 코드가 계산하고, AI는 묶기·문장·검토를 맡습니다. 가상 자료에는 화면과 PDF에 '가상' 또는 '가정' 꼬리표가 붙습니다.

```mermaid
flowchart LR
  H[홈<br/>역할별 KPI·헤드라인·오늘 결정할 것] --> D[② 설문 초안<br/>AI 문항 제안 → 초안에 넣기]
  D --> Q[응답 화면 QR<br/>휴대폰 응답]
  Q --> I[응답함<br/>새 응답 배지]
  I --> R[④ 주간 보고서<br/>고객층 지도·근거 서랍]
  R -->|근거 부족| D
  R --> P[⑤ 다음 질문·실행안<br/>안건화]
  P --> M[회의안 PDF<br/>회의 뒤 채택은 결정 기록에]
  M --> J[⑥ 판정<br/>최초 상기·판매 KPI 이중 차이]
  J --> H
```

| 항목 | 내용 |
|---|---|
| 대표 KPI | 최초 상기(인스탁스) 캠페인 전후 차이. 회당 2,000명, 목표 +4%p(가정). 판정 기준은 응답 전에 잠금 |
| 역할별 결과물 | 주간 보고서(화면·A4 PDF)에 역할마다 요구 KPI 표와 절(영업: 구매 요인·장벽·혜택·추가 구매, MD: 구성·가격·시나리오별 초도 수량·소싱, 브랜드: 채널·참여 프로그램) |
| 연결 고리 | 고객 답 인용 → 메시지 후보 → 실행안(참여 방식) → 볼 지표 → 판정 기준을 보고서·실행안·회의안·브리프가 같은 규칙으로 보여 줌 |
| 가상 자료 | 시연 조사 응답(캠페인 전 2,300건, 캠페인 후 2,000건, 분포는 가정 값), 판매·재고·원가(가상·가정, 근거는 [docs/가상데이터_근거표.md](docs/가상데이터_근거표.md)) |
| 네 사업 | 인스탁스 외 리테일·이미징·이커머스도 같은 흐름(응답 전에는 '응답 대기' 안내와 입력값 표시) |
| 시험 | 전체 시험 통과. 주관식 묶기 가상 확인 세트 규칙 90/120(모델 점수는 키 없이 못 냄), 브랜드 읽기 확인 세트 108/117. 방법을 잠근 뒤 확인 세트를 한 번만 채점 |
| 비용 | 시연은 가상 모델로 돌아 키 없이 같은 화면. 실제 모델은 키를 넣었을 때만, 실행마다 비용 상한 |

## 화면

| | |
|---|---|
| ![홈](docs/images/조사모드/01_홈.png) 홈: 역할별 KPI, 헤드라인, 오늘 결정할 것, 고객층 지도 | ![응답함](docs/images/조사모드/02_응답함.png) 응답함: 방금 들어온 응답 |
| ![보고서](docs/images/조사모드/03_주간보고서.png) ④ 주간 보고서: 방금 응답까지 다시 계산 | ![근거 서랍](docs/images/조사모드/04_근거서랍.png) 근거 서랍: 구간, 대표 답, 반대 신호 |
| ![안건화](docs/images/조사모드/05_안건화.png) ⑤ 실행안 비교에서 안건화 | ![회의안](docs/images/조사모드/06_회의안_첫쪽.png) 회의안 PDF 첫 쪽 |
| ![판정](docs/images/조사모드/07_판정.png) ⑥ 판정: 최초 상기와 판매 KPI | ![요구 KPI 표](docs/images/조사모드/08_요구KPI표.png) 역할별 요구 KPI 표와 출처 |
| ![결정 기록](docs/images/조사모드/09_결정기록.png) 결정 기록 | ![주관식 묶기 시험](docs/images/조사모드/10_주관식묶기시험.png) 가상 시험 세트 채점 |

## 조사 모드 시작

시연 고정본을 처음 한 번 만들고(아래 첫 두 줄), 고정본에서 작업본을 다시 만든 뒤 담당자 화면(8501)과 응답 화면(8502)을 함께 켭니다. 시작 상태는 응답함 배지 0, 안건 0개, 결정 기록 1건입니다.

```bash
.venv/bin/axagent study-demo --reset
```

```bash
sqlite3 data/runs/study_demo.sqlite ".backup data/runs/study_fixed.sqlite"
```

```bash
.venv/bin/axagent study-demo --restore
```

```bash
.venv/bin/axagent demo-start
```

휴대폰 응답은 같은 와이파이에서 `--lan`, 밖에서는 `--tunnel`. 그 밖의 조사 모드 명령은 `study-sim`(판정 규칙 시뮬레이션), `feedback-eval`·`brand-test`(시험 세트 채점).

| 문서 | 내용 |
|---|---|
| [docs/평가표_조사모드.md](docs/평가표_조사모드.md) | 과제 요구와 화면 위치 |
| [docs/조사모드_설계.md](docs/조사모드_설계.md) | 조사 모드 설계 |
| [docs/판정_시뮬레이션.md](docs/판정_시뮬레이션.md) | 판정 규칙이 효과를 잡는 비율 |
| [docs/브랜드_읽기_시험.md](docs/브랜드_읽기_시험.md) | 최초 상기 브랜드 읽기 시험 |
| [docs/가상데이터_근거표.md](docs/가상데이터_근거표.md) | 가상 판매·재고·원가의 근거 |

조사 모드 코드는 `src/axagent/study/`(집계, 근거, 판정, 보고서·회의안 PDF, 요구 KPI)와 `src/axagent/ui/study_*.py`(화면)에 있습니다.

# 거래처 모드

## 한 화면 요약

| 항목 | 내용 |
|---|---|
| 하는 일 | 회사 파일을 받아 표준 표로 정리하고, 숨은 위험 거래처와 원인을 찾아, 액션 목록 안에서 처방을 고르고, 사람 승인을 받아 할 일로 내림 |
| AI가 맡는 것 | 열 매핑 제안, 원인 코딩, 거래처마다 다음 행동 고르기, 처방 고르기와 카드 글, 다른 모델의 검토, 회차 사이 새 소식 판단 |
| 코드가 맡는 것 | 숫자 계산(효과, 비용, 성공 가능성, 순위), 인용과 숫자 검사, 금지 표현 검사, 비용과 호출 상한, 실패 때 규칙 대체 |
| 사람이 맡는 것 | 열 매핑과 데이터 모드 확인, 원인 일부 확인, 인터뷰 마감, 처방 실행 승인(승인 ②), 다음 회차 설문 배포 승인(승인 ①) |
| 순환 | 승인한 처방은 오늘 할 일이 되고, 완료는 실행 기록으로 남고, 다음 회차 결과는 '우리 처방 결과' 사례로 쌓여 다음 처방의 성공 가능성과 후보에 들어감 |
| 안전 | 모델로 나가는 글은 모두 가림기를 거침. 가림 시험에서 가로챈 요청 52건 중 가림 사전 값이 남은 요청 0건 |
| 시연 자료 | 가상 회사와 가상 상호로 만든 자료. 화면의 숫자는 흐름 확인용이며 성능 숫자가 아님 |

## 구조와 흐름

전체 구조. 모든 모델 호출은 경계 층(가림, 인용·숫자 검사, 금지 표현, 비용·턴 상한, 응답 캐시, 규칙 대체)을 지납니다.

![전체 구조](docs/images/01_전체구조.png)

한 회차 흐름. 여덟 단계와 사람 확인 지점입니다.

![한 회차 흐름](docs/images/02_한회차흐름.png)

순환과 학습. 실행한 처방의 결과가 다음 처방으로 돌아옵니다. 한 원인에서 성공이 2건 쌓이면 그 액션이 후보에 들어갑니다.

![순환과 학습](docs/images/04_순환과학습.png)

에이전트끼리 넘기기. 갱신 에이전트가 고른 다시 조사와 처방 다시는 오케스트레이터와 처방 경로가 실제로 받아 처리합니다.

![에이전트끼리 넘기기](docs/images/05_에이전트끼리넘기기.png)

## 화면

홈. 이번 회차 숫자, 이번 주 에이전트가 한 일, 어디를 어떻게.

![홈](docs/images/화면_홈.png)

고객 상세의 에이전트 기록. 갱신 에이전트의 도구 호출과 결정, 처방 경로로 넘긴 기록.

![에이전트 기록과 넘기기](docs/images/화면_에이전트기록_넘기기.png)

기대와 실제. 처방마다 출처(회차, 갱신)와 실행 여부, 예상 범위와 다음 회차 결과(시연은 가상 결과 예시).

![기대와 실제](docs/images/화면_기대와실제_순환.png)

## 빠른 시작

설치와 시험.

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[all,hwp,dev]"
```

```bash
.venv/bin/pip install -e ".[ui]"
```

```bash
cp .env.example .env
```

```bash
.venv/bin/pytest -q
```

시연 화면(고정본 복원 뒤 열기, 키 없이도 응답 캐시로 돎).

```bash
.venv/bin/python scripts/demo_fixed.py restore
```

```bash
.venv/bin/axagent ui --db data/runs/demo.sqlite
```

브라우저에서 http://127.0.0.1:8501 을 엽니다. 이 컴퓨터에서만 열리고 사용 통계는 보내지 않습니다. 고정본 파일(data/runs/demo_fixed.sqlite)은 저장소에 없고 시연 컴퓨터에만 있습니다.

## 문서 안내

| 문서 | 내용 |
|---|---|
| [docs/workflow.md](docs/workflow.md) | 본선 워크플로우와 단계 |
| [docs/decisions.md](docs/decisions.md) | 확정 사항 D1~D5 |
| [docs/evaluation.md](docs/evaluation.md) | 본선 평가 방법 |
| [docs/scenarios.md](docs/scenarios.md) | 상황별 예시 |
| [docs/백테스트_Olist.md](docs/백테스트_Olist.md) | 공개 데이터 백테스트 |
| [docs/파일읽기_정확도.md](docs/파일읽기_정확도.md) | 파일 읽기 정확도 시험 |
| [docs/setup-hwp.md](docs/setup-hwp.md) | HWP 읽기 환경 |
| [docs/build-checklist.md](docs/build-checklist.md) | 구현 체크리스트 |

### 명령 모음

데모 파이프라인(가상 공급자, 매핑 승인에서 멈춤). 공급자는 .env의 AX_LLM_PROVIDER(openai, anthropic, fake).

```bash
.venv/bin/axagent new --run
```

```bash
.venv/bin/axagent approve <run_id>
```

본선 파이프라인(survey). 파일을 읽고 열 매핑 확인에서 멈춤.

```bash
.venv/bin/axagent new --pipeline survey --run --config '{"inputs": ["data/응답.xlsx", "data/주문.csv"]}'
```

```bash
.venv/bin/axagent show <run_id> mapping > m.json
```

```bash
.venv/bin/axagent put <run_id> mapping m.json
```

```bash
.venv/bin/axagent approve <run_id>
```

매핑을 고칠 것이 있으면 show로 받아 고친 뒤 put. approve를 누를 때마다 다음 승인 지점까지 진행(표준 표와 데이터 모드, 응답 표와 품질 필터, 원인 코딩).
원인 코드를 고칠 때만 아래 명령.

```bash
.venv/bin/axagent put <run_id> cause_overrides --value '{"3": "C05"}'
```

시연 씨앗(가상 모델로 시연 실행을 새로 만듦, API를 부르지 않음).

```bash
.venv/bin/python scripts/demo_seed.py --db data/runs/demo.sqlite
```

그 밖의 명령은 `.venv/bin/axagent --help`(new, run, status, approve, reject, show, put, list, usage, backtest, cases, append, watch, update, ui, respond). 실제 API 확인은 `scripts/api_check.py`(가상 데이터, 요청 본문은 data/api_test/), 녹화 순서 점검은 `scripts/demo_walk.py`, 본선 리허설은 `scripts/rehearsal_data.py`와 `scripts/rehearsal_run.py`.

## 저장소 구성

| 경로 | 역할 |
|---|---|
| `src/axagent/state/` | 상태 기계(Runner, Pipeline, Step)와 SQLite 저장소. 승인 대기, 반려 뒤 되돌아가기, 실패 지점부터 재개 |
| `src/axagent/llm/` | 모델 교체 계층(OpenAI, Claude, 가상). 응답 캐시와 호출 기록, 단계별 모델, 상한과 속도 제한 |
| `src/axagent/boundary/` | 경계 장치. 가림기, 인용 감싸기, 금지 표현 검사, Agents SDK 설정(추적 끔, 가드레일, 상한) |
| `src/axagent/ingest/` | 파일 읽기, 표준 표 정의, 열 매핑, 데이터 모드와 기간, 응답 표와 품질 필터 |
| `src/axagent/coding/`, `knowledge/` | 원인 코딩(인용 검사), 회사 문서 지식 추출 |
| `src/axagent/analysis/`, `cases/`, `sectors/` | 사각지대 점수와 후보, 사례 조사, 섹터와 업종 지수 |
| `src/axagent/decide/` | 오케스트레이터, 처방, 카드, 검토, 액션플랜, 인터뷰, 기획 연결 |
| `src/axagent/track/` | 이어 붙이기, 달라진 점, 갱신 실행과 넘기기, 순환 잇기 |
| `src/axagent/review/` | 승인 카드, 담당 역할, 표시 규칙, 안전장치 기록 |
| `src/axagent/ui/` | 담당자 화면(Streamlit). `axagent ui`로 엶 |
| `src/axagent/pipelines/` | 파이프라인 등록부(survey, update, plan, demo) |
| `docs/assets/` | 설정값 표, 액션 목록, 원인 코드표, 가정값 |

## 원칙

- 숫자(효과, 성공 가능성, 비용, 우선순위)는 코드가 계산하고 모델에는 숫자를 만들게 하지 않음
- 처방은 액션 목록 안에서만 고름
- 설문 배포와 액션 실행처럼 되돌리기 어려운 단계는 사람 승인 뒤 진행
- 공급자 전환은 AX_LLM_PROVIDER 한 줄, 현장 모델명은 AX_LLM_MODEL
- 모델로 나가는 글은 모두 가림기를 지남. OpenAI 응답 저장(store)과 Agents SDK 추적은 끔
