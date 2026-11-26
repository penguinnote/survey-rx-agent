# HWP 읽기 환경 준비

본선 자료가 한글 문서로 올 때를 대비한 설치 방법이다. 읽는 순서는 [workflow.md](workflow.md) 0단계 2번을 따른다.

## 읽기 경로

| 형식 | 경로 | 필요한 것 |
|---|---|---|
| HWPX | 압축 XML을 직접 읽음 | 없음 |
| HWP5 | LibreOffice와 H2Orestart로 DOCX 변환 후 읽음 (표 유지) | LibreOffice, H2Orestart 확장 |
| HWP5 | 위가 실패하면 hwp5txt(pyhwp)로 본문 텍스트만 읽음. 지식 카드에 '표 내용 빠짐' | pyhwp |
| HWP5 | 둘 다 실패하면 지식 카드 맨 위 '읽지 못한 문서'. 운영진에게 PDF나 DOCX를 요청 | 없음 |

hwp5txt는 표 안의 글을 읽지 못한다(표 자리에 `<표>`만 남음). 공개 샘플 두 개에서 표 칸 78개 중 0개, 8개 중 0개를 읽었다. 그래서 LibreOffice를 먼저 쓴다.

LibreOffice 변환 규칙 (`ingest/readers.py`)
- 한 번에 하나만 변환한다(프로세스 안 잠금과 파일 잠금).
- 전용 설정 폴더를 쓴다(`-env:UserInstallation`). 처음 한 번 사용자 설정을 `~/.cache/axagent/libreoffice/`로 복사해 H2Orestart 등록을 유지한다. 위치는 `AX_LO_PROFILE`로 바꿀 수 있다. 전용 설정에 H2Orestart가 없으면 HWP5 변환을 하지 않고 실패로 넘긴다(확장 없이 바꾸면 깨진 글이 나옴).
- 파일당 60초. 넘으면 프로세스를 끝내고 변환 실패로 본다.
- 출력 파일이 없거나 글이 20자 미만이면 변환 실패로 보고 다음 경로로 넘어간다.

## 1. pyhwp

```bash
.venv/bin/pip install pyhwp six
```

Python 3.13에서는 pyhwp가 `six`를 의존성으로 설치하지 않는다. 빠지면 hwp5txt가 `ModuleNotFoundError: No module named 'six'`로 멈춘다. `pip install -e ".[hwp]"`로 설치하면 둘 다 들어간다.

```bash
.venv/bin/hwp5txt 샘플.hwp | head
```

2026-11-18에 Python 3.13 가상환경에서 설치와 실행(`hwp5txt --version`, pyhwp 0.1b15)을 확인했다. 실제 HWP5 파일로 읽기를 확인하는 일은 `tests/fixtures/hwp/` 샘플이 들어온 뒤에 한다.

## 2. LibreOffice

```bash
brew install --cask libreoffice
```

설치 위치는 `/Applications/LibreOffice.app/Contents/MacOS/soffice`다. 코드는 PATH의 `soffice`를 먼저 찾고, 없으면 이 위치를 찾는다.
설치 파일이 크다(수백 MB). 디스크 여유 공간을 먼저 확인한다.

## 3. H2Orestart 확장

LibreOffice는 HWP5 문서를 기본으로 열지 못할 수 있다. H2Orestart는 HWP 문서를 여는 LibreOffice 확장이다.

1. H2Orestart 공개 저장소(GitHub의 ebandal/H2Orestart)의 Releases에서 `H2Orestart.oxt`를 받는다.
2. 아래 명령으로 설치한다. LibreOffice 화면의 도구 메뉴, 확장 관리자에서 추가해도 된다.

```bash
/Applications/LibreOffice.app/Contents/MacOS/unopkg add H2Orestart.oxt
```

3. 변환을 확인한다.

```bash
/Applications/LibreOffice.app/Contents/MacOS/soffice --headless --convert-to docx --outdir /tmp 샘플.hwp
```

## 확장이 없을 때의 오류

이 저장소의 코드는 변환이 실패하면 아래 형태로 알린다.

```
LibreOffice 변환 실패 (exit N): <LibreOffice가 낸 메시지>
LibreOffice 변환이 60초를 넘어 멈춤 (변환 실패)
LibreOffice 변환 결과가 비어 있음 (변환 실패)
변환 전용 LibreOffice 설정에 H2Orestart가 없습니다 ...
```

2026-11-19 확인. 확장 없는 설정으로 HWP5를 바꾸면 오류 없이 깨진 글(17,269자, 표 0개)이 나온다. 그래서 전용 설정에 H2Orestart가 없으면 변환하지 않는다.
읽을 수 없는 파일은 전용 설정에서 `Error: source file could not be loaded`가 나오고 출력 파일이 없다. 예전에 가짜 HWPX가 조용히 실패한 것은 사용자가 띄워 둔 LibreOffice와 기본 설정 폴더를 함께 써서 변환이 그쪽으로 넘어갔기 때문이었다.

## 손으로 하는 대체 방법

이 맥에는 Hancom Office HWP Viewer가 설치되어 있다. 자동 경로가 모두 실패하면 뷰어로 파일을 열고 PDF로 인쇄한 뒤 PDF로 넣는다.

## 설치 확인 기록

2026-11-19. LibreOffice 26.8.3.1이 `/Applications/LibreOffice.app`에 있다(808MB, PATH에는 없음. 코드가 이 위치를 찾는다).
`unopkg list`로 H2Orestart 0.8.0이 사용자 확장으로 등록된 것을 확인했다. H2Orestart는 Java 확장이고 Java 21이 설치되어 있다.
머리 없는 변환(`soffice --headless --convert-to docx`)은 txt로 확인했다. 공개 HWP5 샘플 두 개는 표 8개, 2개를 유지한 채 변환됐고(3.06초, 0.76초), HWPX 직접 읽기는 LibreOffice 변환과 표 4개가 칸마다 같다.

