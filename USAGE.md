# 사용법

회의나 강의를 녹음하면 실시간 자막을 띄우고, 끝나면 최종 회의록·요약·결정사항·할 일을 만들어 주는 도구입니다.
설치는 [README.md](README.md), 내부 구조는 [docs/04-architecture.md](docs/04-architecture.md)를 보세요.

## 1. 실행

```powershell
.\.venv\Scripts\Activate.ps1
python scripts/run_all.py      # Backend :8000, ASR :8001, Web :5180 을 함께 띄움
```

- 브라우저에서 **http://localhost:5180** 을 엽니다.
- 끌 때는 `Ctrl+C`를 누릅니다. 셋 중 하나가 죽으면 `run_all.py`가 나머지도 멈춥니다.
- `run_all.py`로 끄면 Vite(웹)가 남아 있을 수 있습니다. 다시 띄우기 전에 남은 `node` 창을 닫으세요. 그대로 두면 새 웹이 5181 포트로 뜹니다.
- 코드를 바꾼 뒤에는 백엔드를 다시 시작해야 반영됩니다.
- 터미널을 나눠 띄울 때는 다음 세 개를 각각 실행합니다.
  - `python -m backend.app.main`
  - `python -m asr.app.main`
  - `cd web; npm run dev`

`.env`에서 확인할 것:

| 항목 | 의미 |
|---|---|
| `LLM_PROVIDER=openai`, `OPENAI_API_KEY` | 요약·분석에 OpenAI 사용 (없으면 로컬 Ollama 또는 규칙 기반) |
| `HF_TOKEN` | pyannote(화자 임베딩) 모델 다운로드 |
| `KEEP_LIVE_AUDIO` | `false`면 종료 처리가 모두 성공한 뒤 녹음 파일을 지움 |
| `SYSTEM_AUDIO_CAPTURE` | 장치 재생음 녹음 사용 여부 (기본 `true`) |
| `CAPTURE_DIR` | 장치 녹음 저장 위치 (기본 `data/captures`) |
| `CAPTURE_ALLOWED_ORIGINS` | 장치 녹음 제어를 허용할 웹 주소 (기본 `localhost`/`127.0.0.1`의 5180·5173) |

## 2. 화면 구성

상단 메뉴: **Chat** · **Meetings ▾** (Live Meeting, Upload, All Meetings, Recurring) · **Summary** · **Settings**

| 메뉴 | 하는 일 |
|---|---|
| Chat | 회의 내용에 대해 질문합니다. 선택한 회의나 전체 회의에서 근거를 찾아 답합니다. |
| Meetings ▸ All Meetings | 전체 회의 목록. 정기 회의 회차는 한 줄로 묶이고 펼쳐 볼 수 있습니다. |
| Meetings ▸ Recurring | 정기 회의를 만들고, 회차를 시작하고, 아직 열린 할 일과 지난 회차를 봅니다. |
| Meetings ▸ Live Meeting | 회의 만들기(Create Meeting) → 목소리 등록(Enroll Voices) → 녹음(Record Live). 사이드바에서 저장된 회의를 고르면 회의 만들기 칸은 숨겨집니다. |
| Meetings ▸ Upload | 이미 있는 녹음 파일을 올려 회의를 만듭니다. |
| Summary | 선택한 회의의 요약·결정사항·할 일, 화자 이름 바꾸기 |
| Settings | 왼쪽 메뉴: Webhooks(Slack 채널 등록·삭제) · Email(메일 서버 상태, 받는 사람 저장) · Profile(내 이름·내 저장 목소리) · Speakers(여러 회의에서 다시 쓸 화자 저장) · Theme(System/Light/Dark) · Language(요약·챗봇 답변 언어) |

오른쪽 위 **New Meeting** 버튼은 일회성 회의를 바로 새로 만듭니다.

## 3. 화자 저장 (선택)

**Settings ▸ Speakers → Register Speaker**

1. `Name`, `Speaker ID (unique)`를 입력합니다.
2. 목소리를 녹음하고 `Save speaker`를 누릅니다.

저장한 화자는 회의를 만들 때 `Saved speakers`에서 고를 수 있습니다. 회의를 지워도 저장한 화자는 남습니다.

## 4. 마이크로 회의 녹음

**Meetings ▸ Live Meeting**

1. **Create Meeting**
   - 기본으로 채울 것: `Title`, `Agenda`
   - 참가자: `Saved speakers`에서 고르거나, `Other participants`에 쉼표로 적습니다.
   - 정기 회의 회차라면 `Recurring meeting`에서 해당 정기 회의를 고릅니다. 일회성이면 `None — one-off meeting`.
2. **Enroll Voices**
   - 참가자마다 화면의 문장을 소리 내 읽고 `Save this voice`를 누릅니다.
   - 저장 화자로 고른 사람은 이미 등록돼 있습니다.
   - "Everyone is enrolled"가 뜨면 아래 Record Live로 갑니다.
3. **Record Live**
   1. `Where are the voices?`에서 **In the room**을 고릅니다.
   2. `Start recording`을 누릅니다. 말할 때마다 자막과 화자 이름이 붙습니다(회색 줄은 임시 자막).
   3. `Stop recording`을 누릅니다.
   4. `End meeting and create notes`를 누릅니다.
4. 종료 처리:
   1. Qwen3가 저장된 발화를 다시 받아 적어 최종 회의록을 만듭니다.
   2. OpenAI가 요약·결정사항·할 일을 만듭니다.
   3. "Meeting notes are ready"가 뜨면 끝입니다.

마이크 모드는 참가자 전원의 목소리를 등록해야 시작할 수 있습니다.

## 5. 이 PC에서 재생되는 소리 녹음 (강의·온라인 회의)

Firefox로 틀어 둔 강의나 Zoom·Teams 소리처럼 **이 PC 스피커/헤드셋으로 나오는 소리**를 백엔드가 직접 녹음합니다(Windows 전용).
온라인 회의에서는 **내 마이크도 함께** 녹음할 수 있습니다. 통화 소리에는 내 목소리가 들어 있지 않기 때문입니다.

| 모드 | 녹음하는 것 | 쓰는 경우 |
|---|---|---|
| **Online call + my voice** | 이 PC에서 나오는 소리 + 이 PC의 마이크 (섞어서 한 녹음) | 내가 참여하는 Zoom·Teams 회의 |
| **Call or lecture only** | 이 PC에서 나오는 소리만, 마이크는 꺼 둠 | 듣기만 하는 강의·발표 |
| **In the room** | 브라우저 마이크 (참가자 목소리 등록 필요) | 한 공간에 모인 회의 |

1. **Create Meeting**에서 회의를 만듭니다. 참가자는 비워도 됩니다.
   - 목소리 등록(Enroll Voices)은 하지 않아도 됩니다.
   - 등록되지 않은 사람은 `Speaker 1, 2…`(한국어 화면은 `화자 1, 2…`)로 자동 구분되고, 회의가 끝나면 pyannote로 한 번 더 바로잡습니다.
2. **Record Live**의 `Where are the voices?`에서 **Online call + my voice** 또는 **Call or lecture only**를 고릅니다.
3. `Call audio from`에서 **지금 소리가 나는 출력 장치**를 고릅니다. `(default)`가 Windows 기본 장치입니다.
   - **Online call + my voice**면 `Your microphone`도 고릅니다. **헤드셋을 쓰세요.** 스피커로 들으면 마이크가 상대 목소리를 다시 담아 메아리가 생깁니다.
   - 헤드셋을 꽂거나 뺐다면 `Refresh devices`를 누르세요.
4. `Start recording`을 누르고 회의나 강의를 재생합니다. 녹음 화면에는 다음이 보입니다.
   - REC 표시, 경과 시간, 입력 레벨
   - 상태: `Recording` / `Silent` (재생이 멈춤, 녹음은 계속됨) / `Device disconnected` (장치가 끊김, 그때까지는 저장됨)
   - 실시간 Whisper 자막
5. 끝나면 `End meeting and create notes`를 누릅니다. 녹음이 멈추고 마지막 오디오까지 저장된 뒤 다음이 이어집니다.
   1. pyannote로 화자 다시 나누기
   2. Qwen3 최종 전사
   3. OpenAI 요약
   - 버튼을 여러 번 눌러도 종료 작업은 한 번만 돕니다.
6. **Summary** 페이지의 `Speaker names`에서 `Speaker 1` 등을 실명으로 바꾸고 `Save names`를 누릅니다.
   회의록·요약·결정·할 일 담당자가 함께 바뀌므로, 그다음 Slack이나 이메일로 보내면 실명으로 나갑니다.
   이메일은 Summary의 **Send by Email**에서 저장한 받는 사람을 고르거나 주소를 직접 적어 보냅니다(.env에 SMTP 설정 필요).

알아둘 점:

- 알림음, 음악, 다른 앱 소리 등 **그 장치로 나오는 모든 소리가 함께 녹음됩니다.** 녹음 중에는 다른 소리를 끄세요.
- 재생을 잠깐 멈춰도 녹음은 이어집니다. 멈춘 동안은 무음으로 채워집니다.
- 녹음 화면(탭)을 닫으면 약 30초 뒤 자동으로 녹음이 멈춥니다. 새로고침하면 진행 중인 녹음 화면으로 다시 붙습니다.
- 녹음은 전사와 상관없이 곧바로 `data/captures/<회의 번호>/<녹음 id>/`에 저장됩니다.
  - `device.wav`: 원본 전체
  - `segments/*.wav`: 발화 조각
  - `manifest.json`: 녹음 정보
- 최종 Qwen3는 저장된 조각 **전부**를 읽습니다. 실시간 자막이 실패한 구간도 최종 회의록에 들어갑니다.
- 최종 전사가 실패하면(예: ASR 서버 꺼짐) "Final transcript failed"가 뜨고 오디오는 그대로 남습니다.
  - ASR을 다시 띄운 뒤 `Retry final transcript`를 누르세요.
- 저장 자체가 실패하면 "Saving the recording failed"가 뜨고 종료 작업을 시작하지 않습니다. 디스크 공간과 폴더 권한을 확인하세요.
- 장치 녹음 제어는 이 PC의 웹 화면에서만 됩니다. 다른 주소로 웹을 띄웠다면 `.env`의 `CAPTURE_ALLOWED_ORIGINS`에 추가하세요.

## 6. 녹음 파일 올리기

**Meetings ▸ Upload → Start from a recording**

1. `Title`, `Agenda (optional)`을 입력합니다.
2. `Audio file`을 고르고 `Upload and create meeting`을 누릅니다.

ASR 서버가 화자를 나누고 받아 적어 새 회의를 만듭니다. 요약은 **Summary** 페이지에서 만듭니다.

## 7. 정기 회의와 할 일 추적

1. **Meetings ▸ Recurring → New recurring meeting**에서 `Name`(예: "Weekly dev sync")을 입력하고 `Create`를 누릅니다.
2. 회차마다 `Start new session`을 누릅니다. 그 정기 회의가 지정된 상태로 Live meeting이 열리고, 이후는 4·5장과 같습니다.
3. 회차를 끝내면 이전 회차의 열린 할 일과 이번 발언을 비교합니다.
   - 담당자·기한·완료 같은 변경을 근거 발언과 함께 기록합니다.
   - 애매한 것은 "확인 필요"로 따로 둡니다.
4. `Tasks still open`에서 남은 할 일을, `Past sessions`에서 지난 회차를 봅니다.

일회성 회의(강의 포함)는 정기 회의의 할 일을 바꾸지 않습니다.

## 8. 결과 보기와 질문

- **Summary**: 요약, 결정사항, 할 일, 정기 회의라면 할 일 변경 내역.
- **Meetings ▸ All Meetings**: 회의를 골라 회의록을 보거나 삭제합니다. 삭제하면 그 회의의 녹음 파일도 지워집니다.
- **Chat**: 예) "지난주 회의에서 API 보고서 담당자가 누구였지?"

## 9. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| Vite에 `http proxy error … ECONNRESET` / `ECONNREFUSED` | 백엔드(8000)가 꺼졌습니다. `run_all.py` 창의 마지막 오류를 보고 다시 실행하세요. |
| `Online call + my voice` / `Call or lecture only`가 비활성 | 아래에 이유가 나옵니다. 마이크가 하나도 없으면 `Online call + my voice`만 꺼집니다. Windows가 아니거나, `SYSTEM_AUDIO_CAPTURE=false`이거나, PyAudioWPatch가 설치되지 않았거나(`pip install -r requirements.txt`), 출력 장치가 없는 경우입니다. |
| 장치 녹음 중 계속 `Silent` | `Call audio from`이 실제로 소리가 나는 장치인지 확인하세요. 스피커/헤드셋을 바꿨다면 `Refresh devices` 후 다시 고릅니다. |
| 장치 녹음 API가 403 | 웹 주소가 `CAPTURE_ALLOWED_ORIGINS`에 없습니다. |
| 화자가 모두 `미확인`/`Unknown` | 그 회의에 목소리가 등록되지 않았거나 등록 음성과 거리가 멉니다. Enroll Voices에서 다시 등록하세요. |
| "Final transcript failed" | ASR 서버(8001)가 떠 있는지 확인하고 `Retry final transcript`를 누르세요. |
