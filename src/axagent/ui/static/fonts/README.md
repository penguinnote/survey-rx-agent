# 화면 글꼴 (SIL Open Font License 1.1)

본선장에 인터넷이 없어도 뜨도록 글꼴 파일을 앱과 함께 둔다. `src/axagent/ui/.streamlit/config.toml`의 `[[theme.fontFaces]]`가
한 글꼴 이름(AppSans) 아래 Lato(라틴 범위)와 Pretendard(나머지 범위)를 묶는다.

| 파일 | 글꼴 | 받은 곳 | 라이선스 |
|---|---|---|---|
| lato-latin-300-normal.woff2, -400-, -700- | Lato 300, 400, 700 (라틴) | npm `@fontsource/lato@5.2.7` (jsdelivr) | LICENSE-Lato.txt (OFL 1.1) |
| PretendardVariable.woff2 | Pretendard 가변 글꼴 | npm `pretendard@1.3.9` dist/web/variable | LICENSE-Pretendard.txt (OFL 1.1, GitHub orioncactus/pretendard v1.3.9) |
