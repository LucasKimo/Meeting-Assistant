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

다른 회의에서만 고른 저장 화자는 후보에 들어오지 않습니다. 임계값 미만이면 기존처럼 "미확인"입니다.
같은 회의 안에서 이름이 겹치면 회의록 이름(label)이 `Lucas (lucas-kim)`처럼 ID를 붙입니다.
회의를 지워도 `speaker_profiles`는 남습니다.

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
