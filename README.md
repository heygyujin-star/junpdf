# 준PDF (JunPDF)

PySide6 + PyMuPDF로 만든 Windows용 PDF 보기·편집 프로그램.

**받기:** [최신 설치 파일](https://github.com/heygyujin-star/junpdf/releases/latest) (`JunPDF-<버전>.msi`, Windows 10/11 64비트). 한 번 설치하면 그다음부터는 프로그램이 새 버전을 알려 준다.

## 실행

- 바탕화면의 **준PDF** 바로가기
- 또는 `uv run python -m pdf_editor [파일.pdf]`

## 기능

화면은 "서첩" 모양입니다: 왼쪽 초록 기둥(홈·도구 묶음·메뉴), 그 옆에 펼쳐지는 도구 종이(고른 글자 모양을 바로 바꾸는 카드 포함), 위쪽 문서 탭, 떠 있는 빠른 도구, 오른쪽 메모·책갈피·페이지 패널. 홈은 최근 파일을 꽂아 둔 책장입니다.

- **보기:** 여러 파일을 탭으로 열기, 홈(최근 파일, 하나씩 또는 모두 지우기), 확대·축소(Ctrl+휠), 두 쪽씩 보기, 전체 화면(F11), 찾기(Ctrl+F), 글자 선택·복사, 링크 열기
- **PDF 편집:** 글자 추가(누른 자리에서 바로 입력, 글꼴·굵게·기울임·크기·색 고르기, 미리보기), 기존 글자를 본문에서 바로 수정(글자를 누르면 그 자리에 입력 칸이 열리고, 글꼴·크기·색은 따로 뜨는 "글자 모양" 창에서; 원래 글꼴 유지, 여러 줄은 문단 전체로 고치면 줄바꿈·양쪽 맞춤을 원본대로 다시 하고 아래 내용을 밀어 줌, 가운데·오른쪽 맞춤 유지, 인쇄용 CMYK 색 유지, 글상자를 끌어서 이동, 뒤쪽 글자 자동 밀기, 굵기·기울기·장평·자간·불투명도 조절, 밑줄·취소선), 끌어서 고른 글자 모양 한 번에 바꾸기(Ctrl+Shift+D), 글상자·그림 여러 개 골라 맞추기(왼쪽·가운데·오른쪽·위·아래·간격), 표 안의 글자를 끌면 표 통째로 옮기기(Alt+끌기는 글자만), 표의 선을 끌어 칸 너비·줄 높이 조절(Shift+끌기는 뒤 칸 밀기/표 크기 유지), 그림 넣기, 들어 있는 그림 옮기기·크기 조절·지우기·회전·뒤집기·자르기·색 보정·바꾸기·저장(두 번 클릭), 링크, 흰색 덮기, 영역 삭제, 자르기, 워터마크, 머리글·바닥글·쪽번호, 찾아 바꾸기(Ctrl+H)
- **메모:** 형광펜·밑줄·취소선, 메모, 펜, 도형, 스탬프. 선택 도구로 옮기기·크기 조절·지우기(Delete)
- **작성 및 서명:** 서명(그리기·입력·그림), 체크·X·점·날짜, 양식 채우기, 양식 입력란 만들기
- **변환·만들기:** Word, 한글(HWP·HWPX), Excel, 그림, 텍스트로 저장, 한글(HWP·HWPX, 한글 프로그램 없이)·그림·Word·Excel·PowerPoint 파일로 PDF 만들기(Office 파일은 Office 필요), 파일 합치기, 나누기, 압축, 파일 비교
- **인쇄(Ctrl+P):** 미리보기, 프린터·부수·쪽 범위·컬러/흑백·양면·용지·방향·크기, 프린터 속성(스테이플 등)
- **페이지 정리:** 끌어서 순서 바꾸기, 회전, 삭제, 복제, 추출, 끼워 넣기
- **보호:** 암호 걸기·풀기, 교정(완전히 지우고 검게 칠하기), 숨은 정보 지우기
- **저장 안전장치:** 전자서명이 깨지기 전에 묻기, 편집 제한 유지(풀려면 편집 암호 필요), 연 뒤에 밖에서 바뀐 파일을 덮어쓰기 전에 묻기, 저장하지 않은 작업을 30초마다 보관했다가 비정상 종료 뒤 되살리기(`%LOCALAPPDATA%\JunPDF\recovery`, 암호 문서는 암호가 걸린 채로 보관)
- **스캔 글자 인식:** Windows에 들어 있는 글자 인식 사용(파일이 밖으로 나가지 않음)
- 실행 취소/다시 실행(30단계)
- **연결 프로그램:** 메뉴 → PDF 연결 프로그램 등록. 이미 열린 창이 있으면 더블클릭한 파일이 새 탭으로 열림

## AI 도우미 (클로드 연동)

오른쪽 띠의 반짝이 단추(F9)로 엽니다. 보던 문서에 묻고 시킵니다: 요약·질문, 맞춤법·글 고치기, 번역(대화로, 또는 새 쪽으로 붙이기),
표·글·쪽 뽑기, 검토해서 형광펜·메모 달기, 개인정보 가리기, 양식 채우기, 책갈피 만들기, 쪽 지우기·돌리기·옮기기.
문서를 바꾸는 일은 카드로 먼저 보여 주고 허락해야 적용되며 Ctrl+Z로 되돌립니다. 기능은 `docwork.py` 한 곳에 있습니다.

클로드에 닿는 길은 설정 단추에서 고릅니다.

- **클로드 아이디로 쓰기 (기본)**: 이 PC의 클로드 코드(`claude` 명령)를 거쳐 클로드 아이디로 로그인합니다. 쓴 만큼 클로드
  요금제 사용량에서 나가고 따로 드는 요금은 없습니다. 클로드 코드가 없으면 `winget install Anthropic.ClaudeCode`로 설치합니다.
  준PDF는 클로드 코드를 자체 도구 없이 실행하고(`claude_code.py`), 문서 일은 `panel_bridge.py`가 열려 있는 창에 전합니다.
- **API 키로 쓰기**: Anthropic Console 계정의 API 요금이 쓴 만큼 나옵니다. 키는 창에서 넣으면 Windows 자격 증명 관리자에
  보관되고, `ant auth login`이나 `ANTHROPIC_API_KEY`가 있으면 그것을 씁니다
  (ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart).

모델(Opus 5.6 기본, Sonnet 5.6, Haiku 5.5, Fable 5.2), 생각하는 깊이, 웹 검색 허용도 설정 단추에 있습니다.

**클로드 앱에서 준PDF 쓰기**: 설정 단추 → `클로드 앱에 준PDF 연결`. 클로드 앱·클로드 코드에 준PDF를 MCP 서버
(`JunPDF.exe -P -m pdf_editor.mcp_server`)로 등록합니다. 클로드가 고친 문서는 원본 옆에 `이름 (수정).pdf`로 저장되고
원본은 바뀌지 않습니다.

어느 쪽이든 클로드가 읽은 문서 내용은 Anthropic 서버로 전송됩니다.

## 설치 파일

```powershell
uv run --no-sync python installer/build.py
```

`dist/JunPDF-<버전>.msi`가 만들어진다(버전은 `pyproject.toml`). Python이나 다른 프로그램 없이 설치되고, 기본 위치는 `C:\Program Files\JunPDF`이며(설치 화면에서 바꿀 수 있고, Windows가 관리자 확인을 묻는다), 시작 메뉴와 PDF 연결 프로그램에 등록된다. 같은 버전이나 새 버전을 다시 설치하면 앞의 것을 바꾼다.

- `installer/bundle.py` — 필요한 파일만 모으기. 실행 파일은 python.org가 서명한 `pythonw.exe`를 이름만 바꾼 것이다. 서명 없는 exe(PyInstaller, Inno Setup 등)는 Windows 11의 스마트 앱 컨트롤에 막히므로 쓰지 않는다.
- `installer/msi.py`, `dialogs.py`, `build.py` — Windows에 들어 있는 `msi.dll`과 `makecab`으로 MSI 쓰기
- 새 라이브러리를 쓰게 되면 `bundle.py`의 `PACKAGES`에도 넣는다(`tests/test_installer.py`가 확인).

### 업데이트 내보내기

준PDF는 하루에 한 번 GitHub 릴리스(`updater.REPO`)에서 새 버전을 찾고, 있으면 탭 아래 띠로 알린다. `업데이트`를 누르면 설치 파일을 받아 크기와 SHA-256을 확인한 뒤, 창을 닫고 설치하고 다시 연다. 메뉴의 `업데이트 확인...`으로 바로 찾아볼 수도 있다.

새 버전을 내보내는 순서:

1. `pyproject.toml`의 `version`과 `src/pdf_editor/__init__.py`의 `__version__`을 올린다(시험이 둘이 같은지 본다).
2. `uv run --no-sync python installer/build.py`
3. `uv run --no-sync python installer/release.py "바뀐 점"` — `gh`로 릴리스를 만들고 설치 파일을 올린다.

## 시험

```powershell
uv run python -m pytest -q
```

(`pytest.exe`는 Windows 앱 제어 정책에 막히므로 `python -m pytest`로 실행)

## 구조

- `src/pdf_editor/document.py` — 편집 기능 전부 (UI와 무관, 시험 대상)
- `src/pdf_editor/paragraph.py` — 문단·맞춤 알아내기, 문단 다시 짜기
- `src/pdf_editor/reading.py` — 쪽의 글자를 읽는 순서로 정리(찾기·복사·바꾸기·교정·비교가 함께 씀)
- `src/pdf_editor/recovery.py` — 저장하지 않은 작업 보관·되살리기
- `src/pdf_editor/pagetools.py` — 워터마크, 합치기, 나누기, 압축, 교정, 비교
- `src/pdf_editor/convert.py`, `ocr.py` — Word·Excel 변환, 글자 인식
- `src/pdf_editor/hwp.py`, `hwpx.py`, `assets/rhwp/` — 한글 파일을 PDF로, PDF를 한글 파일로 (오픈소스 rhwp, MIT)
- `src/pdf_editor/pictures.py` — 쪽 안의 그림 옮기기·회전·자르기·색 보정, `picture_dialog.py` — 그림 수정 창
- `src/pdf_editor/printing.py` — Windows 인쇄(GDI), `print_dialog.py` — 인쇄 창
- `src/pdf_editor/tables.py` — 표 찾기, 표의 선·칸 색 옮기기, 칸 너비·줄 높이 바꾸기
- `src/pdf_editor/arrange.py` — 글상자·그림 맞추기 계산
- `src/pdf_editor/textmap.py` — 글자표가 빠진 PDF의 글자 되살리기
- `src/pdf_editor/assoc.py`, `single.py` — 연결 프로그램 등록, 열린 창에 파일 넘기기
- `src/pdf_editor/marks.py` — 메모, 양식, 책갈피, 글자 선택
- `src/pdf_editor/app.py`, `features.py`, `viewer.py`, `panels.py`, `dialogs.py` — 화면

## 라이선스

준PDF는 [GNU Affero General Public License v3.0 또는 그 이후 버전](LICENSE)으로 배포한다. PDF 처리에 쓰는 PyMuPDF가 AGPL이기 때문이다. 누구나 쓰고, 고치고, 다시 나눌 수 있으며, 고친 것을 나눌 때는 같은 조건으로 소스를 함께 공개해야 한다. 설치본의 `licenses` 폴더에 준PDF와 함께 들어가는 라이브러리들의 라이선스가 있다.
