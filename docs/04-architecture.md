# 4. 아키텍처

## 4.1 구성도

```
┌────────────┐  HTTP  ┌─────────────────────┐
│  Web UI    │───────►│ Backend :8000       │
│  :5180     │        │ FastAPI + LangGraph │
└─────┬──────┘        └──────────┬──────────┘
      │                          │
      │ /transcribe              │ SQLite
      ▼                          ▼
┌─────────────────────┐   ┌────────────┐
│ ASR :8001           │   │ meeting.db │
│ Qwen3 + pyannote    │   └────────────┘
└─────────────────────┘
            ▲
┌───────────┴───────────┐
│ MCP Server (stdio)    │
│ → Backend REST Tools  │
└───────────────────────┘
```

## 4.2 ASR 파이프라인

```
audio file
  → 16kHz mono
  → pyannote Pipeline (화자 구간)
  → 인접 동일 화자 merge / 짧은 구간 필터
  → Qwen3ASRModel.transcribe(chunks)
  → utterances[{seq, speaker, text, start, end}]
```

보조 경로: `text_hint` Form 필드로 모델 없이 발화 파싱.

### 실시간 화자 매칭 후보

```
화자 관리(/speakers) → speaker_profiles (이름, 고유 speaker_key, 임베딩, data/voices/profiles/<key>.wav)
새 회의 POST /meetings {speaker_ids} → meeting_speakers (meeting_id, profile_id, label)
/live → match_speaker → db.list_voice_embeddings(meeting_id)
        = 그 회의의 voice_profiles(회의별 등록) + 그 회의의 meeting_speakers 연결분
```

다른 회의에서만 고른 저장 화자는 후보에 들어오지 않습니다.

### 자동 화자 번호 (Speaker 1, 2…)

등록 목소리와 임계값 미만이면 `voice_engine.assign_speaker`가 이 회의의 `auto_speakers`(번호별 평균 지문)와 비교합니다.

```
등록 목소리 ≥ SPEAKER_MATCH_THRESHOLD        → 실명
자동 화자 평균 ≥ AUTO_SPEAKER_THRESHOLD(0.5)  → 그 번호 (발화 ≥ AUTO_SPEAKER_MIN_SEC면 평균 갱신)
안 맞고 발화 ≥ AUTO_SPEAKER_MIN_SEC(1.5 s)    → 새 번호
짧은 발화                                     → AUTO_SPEAKER_WEAK_THRESHOLD(0.3) 이상인 가장 가까운 번호, 아니면 미확인
```

중간 자막(partial)은 비교만 하고 번호를 만들지 않습니다. 번호는 회의 단위라 녹음을 끊었다 다시 켜도 이어집니다.
`AUTO_SPEAKERS=false`면 예전처럼 등록되지 않은 사람은 모두 "미확인"입니다.

장치 녹음 회의를 끝내면 `final_asr.refine_capture`가 `device.wav`를 ASR 서버 `POST /jobs/diarize`(pyannote)로 다시 나눕니다.
조각마다 가장 오래 겹치는 pyannote 화자를 붙이고, 그 화자의 이름은 실시간 라벨의 **발화 길이 가중 다수결**로 정합니다
(같은 녹음 안의 두 pyannote 화자는 같은 이름을 못 가짐 → 더 긴 쪽이 가짐). 자동 번호는 첫 등장 순서로 1부터 다시 매기고,
회의록의 화자들을 `participants`에 넣습니다. pyannote가 실패하거나 `FINAL_DIARIZE=false`면 실시간 라벨을 그대로 씁니다
(종료 결과 `final_asr.diarize.status`).

이름 바꾸기: `POST /meetings/{id}/speakers/rename {"renames": {"Speaker 1": "김철수"}}` → `db.rename_speakers`가 한 트랜잭션으로
회의록·참가자·요약·결정·액션(assignee·task)·정기 회의 할 일(이 회차가 정한 담당자, 변경 이력, 검토 항목)·`auto_speakers`를 바꿉니다.
자유 문장에서는 `Speaker 1`이 `Speaker 10`에 걸리지 않게 앞뒤를 확인하고, 자동 라벨은 한/영(`화자 1`/`Speaker 1`) 둘 다 찾습니다.
두 라벨을 같은 이름으로 바꾸면 합쳐집니다. 슬랙 전송은 DB를 읽으므로 바꾼 뒤 보내면 실명으로 나갑니다.
화면: Summary 페이지의 "Speaker names" (`web/src/components/SpeakerNames.tsx`).
같은 회의 안에서 이름이 겹치면 회의록 이름(label)이 `Lucas (lucas-kim)`처럼 ID를 붙입니다.
회의를 지워도 `speaker_profiles`는 남습니다.

### 장치 재생음 녹음 (Windows WASAPI loopback)

Firefox 강의나 Zoom·Teams 소리처럼 **이 PC에서 재생되는 소리**를 백엔드가 직접 녹음합니다.
웹(Record Live → `Call or lecture only` / `Online call + my voice`)은 시작·종료와 상태 조회만 합니다.
`Online call + my voice`면 백엔드가 이 PC의 WASAPI 마이크도 열어(`POST /capture/{id}/start {mic_index}`) 두 소리를 섞은
한 스트림으로 녹음합니다. 마이크가 기준 시간축이고 loopback은 그 위에 더하며, 아직 섞지 않은 마이크 분량보다
0.3 s 넘게 앞선 loopback만 버려 시계 차이를 맞춥니다. 섞인 소리를 그대로 분할·전사하므로 내 목소리도 자동 화자 번호와
종료 후 pyannote 재분리에 들어갑니다. 테스트 전용 `CAPTURE_FAKE_MIC=<wav>`로 가짜 마이크를 붙일 수 있습니다.
코드: `backend/app/system_capture.py`(캡처), `final_asr.refine_capture`(최종 전사), `web/src/audio/systemCapture.ts`(폴링).

```
POST /capture/{id}/start {device_index}
  └ 리더 스레드: loopback 스트림 → mono → 16 kHz
       ├─ CAPTURE_DIR/<회의>/<녹음>/device.wav     원본, 전사를 기다리지 않고 바로 기록
       └─ 발화 분할(segmenter.ts와 같은 규칙)
            ├─ segments/NNNN.wav + manifest.json     조각을 먼저 저장
            ├─ 전사 큐 → voice_engine.transcribe_live(require_ready=False)   ← 실시간 Whisper 자막
            └─ 말하는 중 1.2 s마다 transcribe_partial                        ← 회색 임시 자막
GET /capture/{id}/status   0.5 s마다(상태·레벨·임시 자막·새 회의록 줄). 30 s 끊기면 자동 정지
POST /capture/{id}/finish  stop(마지막 오디오 저장, 파일 닫기) → 저장 확인 → 종료 작업 1회
  └ refine_capture: device.wav → pyannote(화자 재분리) · manifest의 조각 전부 → Qwen3
                    → 녹음 시간순으로 회의록 재구성(화자 다수결·번호 재정렬) → OpenAI 분석
```

- **어떤 오디오를 읽나**: 실시간 Whisper는 분할기가 닫은 조각(메모리, 같은 내용이 `segments/`에도 저장됨)과
  말하는 중의 스냅숏을 읽습니다. 최종 Qwen3는 디스크의 `segments/*.wav` **전부**를 읽습니다.
  Whisper가 실패해 seq가 없는 조각도 포함되어, 최종 회의록에서 그 자리를 채웁니다.
  `device.wav`는 같은 스트림의 원본 전체이며 실패 시 보존·재처리용입니다.
- **무음과 끊김**: 재생이 멈추면 무음을 채워 녹음을 이어가고 상태만 `silent`입니다.
  스트림 오류·중단이면 `disconnected`, 저장 쓰기 실패면 `save_failed`입니다.
- **중복 방지**: 종료 작업 id를 manifest에 적어, 같은 녹음으로 다시 부르면 같은 작업을 돌려줍니다.
  최종 전사가 실패했을 때만 `{"retry": true}`로 다시 돌립니다.
- **정리**: 최종 전사·분석이 모두 성공했을 때만 오디오를 지우고(KEEP_LIVE_AUDIO=false) manifest는 남깁니다.
- **등록 화자**: 참가자를 등록하지 않아도 됩니다. 등록되지 않은 목소리는 `Speaker 1, 2…`로 자동 구분합니다(위 "자동 화자 번호").
  일반 회의는 정기 회의 추적에 들어가지 않습니다.
- **로컬 전용**: loopback 접속 + Host가 localhost + Origin이 `CAPTURE_ALLOWED_ORIGINS` 안 + `X-Meeting-Capture: 1`.
  Vite 프록시를 거치면 Origin은 화면 주소(`http://localhost:5180`), Host는 `127.0.0.1:8000`으로 옵니다.
- **설정**: `SYSTEM_AUDIO_CAPTURE`(기본 true), `CAPTURE_DIR`(기본 `data/captures`), `CAPTURE_ALLOWED_ORIGINS`.
  테스트 전용: `CAPTURE_FAKE_DEVICE=<wav>[;disconnect=<초>]`, `CAPTURE_TEST_FAIL_LIVE=<조각 번호,...>`.

## 4.3 LangGraph

```
START → summarize → decisions → actions → track → quality → END
```

`track`은 정기 회의 회차일 때만 모델을 부릅니다(일반 회의는 그대로 통과).

### 정기 회의 · 할 일 변경 감지

```
recurring_meetings ──< meetings.series_id (회차)
        └──< tracked_tasks ──< task_changes (task_id, meeting_id, field) UNIQUE
                         task_reviews (확인 필요, 반영 안 함) · task_runs (감지 완료 회차)
```

1. 후보: 같은 정기 회의에서 이 회차 이전에 생긴 미완료 할 일 + 마지막 근거 발언 한 줄 (`task_tracking.build_context`)
2. 모델: 이번 회차 회의록(seq 번호) + 후보 → 후보 id / new / ambiguous, 바뀐 필드, 근거 seq
3. 검증(`task_tracking.validate`): 후보 id 소속, 근거 seq 존재, 제안·질문, 담당자 이름·기한 원문이 근거 발언에 있는지, 날짜 확정(`resolve_date`)
4. 반영(`task_tracking.apply`): 정기 회의별 잠금 + 한 트랜잭션. 이 회차 기록을 바꿔 넣고 현재값을 이력에서 재계산.
   현재값 = 회차 순서가 가장 늦은 기록 → 옛 회차를 다시 분석해도 최신 값이 유지됩니다.

| Node | 역할 |
|------|------|
| summarize | 전체 요약 |
| decisions | 결정사항 추출 |
| actions | 액션 아이템 |
| quality | accuracy_score |

`use_llm=true` 이고 `OPENAI_API_KEY`가 있으면 각 노드가 LLM JSON을 사용하고, 실패/미설정 시 규칙 기반으로 폴백합니다.

### 챗봇 그래프

```
START → retrieve → answer → END
```

| Node | 역할 |
|------|------|
| retrieve | 선택 회의 또는 전체 회의에서 질문과 겹치는 회의록·요약·결정·액션을 모음 |
| answer | OpenAI가 있으면 자료 안에서만 답변, 없으면 키워드가 포함된 줄을 답변 |

대화는 SQLite `chat_messages`에 세션별로 저장합니다. 원본 Knowledge 챗봇의 RAG/Chroma 대신 회의 텍스트 검색을 사용합니다.

## 4.4 API

### Backend
- `POST /api/v1/meetings/analyze` → LangGraph 분석 후 DB 저장
- `POST /api/v1/chat` → 질문, 선택 회의, 세션 ID
- `GET /api/v1/chat/{session_id}` → 대화 기록

### ASR
- `POST /transcribe` — multipart audio 또는 text_hint
- `POST /warmup` — 모델 예열
- `GET /health` — 로드 상태 details
