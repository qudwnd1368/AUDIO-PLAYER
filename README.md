# SPOTV AUDIO PLAYER

TV 방송 BGM 리허설용 듀얼 오디오 플레이어입니다. A·B 덱에서 각자 재생 목록과 출력 장치를 선택하고 MP3와 WAV를 동시에 재생할 수 있습니다.

**[Windows 10·11 x64용 v0.7 다운로드](https://github.com/qudwnd1368/AUDIO-PLAYER/raw/refs/heads/main/downloads/SPOTV_PLAYER_07_Win64.zip)** · [설치 및 사용 설명서](docs/windows.txt) · [다운로드 폴더](downloads)

## 새 PC에서 시작하기

1. 위 링크에서 `SPOTV_PLAYER_07_Win64.zip`을 받고 새 폴더에 **전체 압축 해제**합니다.
2. 인터넷에 연결한 상태에서 `setup.bat`을 한 번 실행합니다. `Setup complete`가 표시되면 설치가 끝납니다.
3. `run.bat`을 실행합니다. 다음부터는 이 파일만 실행하면 됩니다.
4. 방송 송출 경로를 분리하고 음량을 낮춘 뒤 각 덱의 출력을 선택합니다. `test_audio` 폴더의 WAV와 MP3를 각 덱에 끌어 놓고 소리를 확인합니다.

Windows용 ZIP에는 앱 전용 Python 3.12가 들어 있어 PC의 Python 3.15를 지울 필요가 없습니다. GitHub의 **Code → Download ZIP**으로 저장소 전체를 받았다면 그 안의 `downloads` 폴더에서 Windows ZIP을 한 번 더 풀어 주세요.

![플레이어에서 두 덱에 테스트 음원을 불러온 화면](docs/player.png)

## 조작 방법

| 조작 | 동작 |
|---|---|
| Tab 또는 덱 클릭 | 네온 테두리가 표시되는 조작 대상 변경 |
| ↑ / ↓ | 선택한 덱에서 이전 또는 다음 행으로 이동 |
| Enter 또는 재생 | 선택한 곡을 처음부터 재생 |
| Space | 일시정지 또는 이어서 재생 |
| 덱의 행을 끌어 놓기 | 재생 순서 변경 |
| 상단 목록 우클릭 → 삭제 | 상단 목록에서만 제거. 원본과 덱 목록은 유지 |

각 덱에서 한 곡 반복, 곡 끝 정지, 다음 곡 중 하나를 고릅니다. 재생 목록은 M3U8로 저장하고 다시 불러옵니다. 원본 파일을 이동하면 저장된 경로로 음원을 찾을 수 없습니다.

**실무 사용 전 확인** — 장치별 출력은 운영체제에서 각각 별도 장치로 인식될 때 사용할 수 있습니다. Scarlett 4i4 단일 장치의 1/2와 3/4 채널 지정, Windows 실기 및 장시간 방송 안정성 검증은 남아 있습니다.

## 소스와 학습 자료

- [플레이어 소스](main.py)와 [필요 패키지](requirements.txt)
- [음원 없이 실행하는 첫 콘솔 예제](learning/dual_cdp.py)와 [함수별 입문 설명서](learning/dual_cdp_guide.md)
- [출력 확인용 테스트 음원](test_audio)

소스에서 직접 실행할 때는 Windows에서 Python 3.12 64비트를 설치하고 저장소 폴더에서 아래 명령을 차례로 실행합니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```
