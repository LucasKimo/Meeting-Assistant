"""Backend FastAPI. 화면과 MCP가 회의 데이터를 주고받는 HTTP API입니다.

이론 — 이 프로세스가 허브인 이유
--------------------------------
웹 화면(web/)과 MCP는 계산을 나눠 갖지 않고, 둘 다 이 서버의 URL을 호출합니다.
그래서 회의 저장, LangGraph 분석, 챗봇, 슬랙 전송의 입구가 여기에 모입니다.

FastAPI는 함수 인자의 타입(Pydantic 모델)을 보고 JSON 본문을 검사하고,
틀리면 422를 돌려줍니다. /docs 에 그 스키마가 자동으로 열립니다.
CORS는 웹 화면(다른 포트)의 브라우저 요청을 받기 위한 허용 헤더입니다.

경로와 담당:
  POST /api/v1/meetings/analyze      LangGraph 요약·결정·액션
  POST /api/v1/chat                  검색 후 LLM 답변 (기본: 로컬 Ollama)
  POST /api/v1/meetings/{id}/slack   슬랙 Incoming Webhook (body.channel_id로 채널 선택)
  GET/POST/DELETE /api/v1/slack/channels  웹에서 등록한 슬랙 채널 (주소는 가려서 응답)
  POST /api/v1/slack/message         직접 쓴 메시지를 채널로 보내기
  POST /api/v1/meetings/{id}/voices  목소리 임베딩 등록
  POST /api/v1/meetings/{id}/live    실시간 발화 (Whisper + 화자 매칭, 회의록에 저장)
  POST /api/v1/meetings/{id}/live/partial  말하는 도중 중간 인식 (저장 안 함)
  POST /api/v1/meetings/{id}/finish  회의 종료 후 분석 그래프 실행

파일 전사(pyannote + Qwen3)는 ASR 프로세스(:8001)가 맡습니다.
웹 화면이 그 결과를 받아 이 서버의 회의록 저장 API로 SQLite에 넣습니다.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from asr.app.services.audio_utils import load_audio_bytes_16k  # noqa: E402
from backend.app import voice_engine  # noqa: E402
from backend.app.graph.chat import run_chat  # noqa: E402
from backend.app.graph.workflow import run_meeting_analysis  # noqa: E402
from backend.app import final_asr, slack_export  # noqa: E402
from shared import config, db, llm  # noqa: E402
from shared.i18n import reset_lang, set_lang, tr  # noqa: E402
from shared.jobs import JobStore  # noqa: E402
from shared.schemas import (  # noqa: E402
    AnalyzeRequest,
    ChatMessageCreate,
    ChatRequest,
    HealthResponse,
    MeetingCreate,
    MeetingUpdate,
    SlackChannelCreate,
    SlackMessageRequest,
    SlackSendRequest,
    TranscriptPayload,
)

KST = timezone(timedelta(hours=9))

app = FastAPI(
    title="류지 프로젝트 Backend",
    description="FastAPI + LangGraph meeting assistant API",
    version="2.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


JOBS = JobStore()

_NODE_LABELS = {
    "summarize": ("요약 작성 중", "Writing the summary"),
    "decisions": ("결정사항 정리 중", "Listing decisions"),
    "actions": ("할 일 정리 중", "Listing action items"),
    "quality": ("결과 점검 중", "Checking the result"),
}


@app.middleware("http")
async def ui_language(request, call_next):
    """화면이 보낸 X-Lang(ko | en)을 이 요청 동안의 언어로 둡니다. 오류 문구·챗봇 답·분석 결과가 따릅니다."""
    token = set_lang(request.headers.get("x-lang") or request.query_params.get("lang"))
    try:
        return await call_next(request)
    finally:
        reset_lang(token)


@app.on_event("startup")
def on_startup() -> None:
    from shared import quiet_logs

    quiet_logs.install()  # hide the 0.5 s progress polling from the access log
    db.init_db()


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        service="backend",
        time=datetime.now(KST),
        details={
            "engine": "langgraph",
            "chat": "retrieve-answer",
            "llm": llm.describe(),
            "openai_configured": bool(config.OPENAI_API_KEY),
            "model": config.LLM_MODEL,
        },
    )


@app.post("/api/v1/meetings")
def create_meeting(payload: MeetingCreate):
    return db.create_meeting(
        title=payload.title,
        participants=payload.participants,
        agenda=payload.agenda,
    )


@app.get("/api/v1/meetings")
def list_meetings():
    return db.list_meetings()


@app.get("/api/v1/meetings/search/{query}")
def search(query: str):
    return db.search_meetings(query)


def _llm_detail(prefix: str, exc: Exception) -> str:
    text = str(exc).lower()
    if llm.provider() == "openai" and any(
        token in text
        for token in ("401", "invalidated", "invalid_api_key", "expired", "incorrect api key")
    ):
        return tr(
            "OpenAI API 키가 거부되었습니다. "
            ".env의 OPENAI_API_KEY를 새로 발급한 키로 바꾼 뒤 서버를 다시 시작하세요.",
            "The OpenAI API key was rejected. Put a new OPENAI_API_KEY in .env and restart the server.",
        )
    return f"{prefix}: {exc}"


@app.post("/api/v1/meetings/analyze")
def analyze(payload: AnalyzeRequest, report=None):
    """저장된 회의록으로 LangGraph를 끝까지 돌리고, 요약·결정·액션을 DB에 덮어씁니다.

    report(0..1, 문구)를 주면 노드가 끝날 때마다 진행률을 알립니다(작업 API용).
    """
    meeting = db.get_meeting(payload.meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    on_step = None
    if report is not None:

        def on_step(done: int, total: int, next_node: str | None) -> None:
            label = _NODE_LABELS.get(next_node or "", ("마무리 중", "Finishing"))
            report(done / total, f"{tr(*label)}… ({done}/{total})")

    try:
        result = run_meeting_analysis(
            meeting_id=payload.meeting_id,
            title=meeting.get("title", ""),
            transcript=meeting.get("transcript") or [],
            on_step=on_step,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_llm_detail(tr("회의 요약 실패", "Meeting summary failed"), exc)) from exc
    updated = db.update_meeting(
        payload.meeting_id,
        summary=result["summary"],
        decisions=result["decisions"],
        action_items=result["action_items"],
        status="analyzed",
    )
    updated["analysis_meta"] = {
        "engine": result["engine"],
        "accuracy_score": result["accuracy_score"],
        "errors": result["errors"],
    }
    return updated


@app.post("/api/v1/jobs/analyze")
def start_analyze_job(payload: AnalyzeRequest):
    """분석을 백그라운드에서 돌리고 job id를 돌려줍니다. 진행률은 GET /api/v1/jobs/{id}."""
    if not db.get_meeting(payload.meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")

    def work(job):
        job.report(0, tr("회의 요약 준비 중…", "Preparing the meeting summary…"))
        return analyze(payload, report=job.span(0, 100))

    return {"job_id": JOBS.start("analyze", work).id}


@app.post("/api/v1/jobs/finish/{meeting_id}")
def start_finish_job(meeting_id: int):
    """회의 종료(최종 전사 + 분석)를 백그라운드에서 돌립니다. 조건 검사는 바로 합니다."""
    _check_can_finish(meeting_id)

    def work(job):
        will_refine = config.FINAL_ASR and final_asr.live_clip_dir(meeting_id).is_dir()
        asr_end = 45 if will_refine else 0
        if will_refine:
            job.report(0, tr("최종 전사 준비 중…", "Preparing the final transcript…"))
        try:
            final = final_asr.refine_transcript(meeting_id, report=job.span(0, asr_end) if will_refine else None)
        except Exception as exc:  # noqa: BLE001
            print(f"[final-asr] failed, keeping live transcript: {exc}")
            final = {"status": "failed", "error": str(exc)[:300]}
        result = analyze(AnalyzeRequest(meeting_id=meeting_id), report=job.span(asr_end, 100))
        result["final_asr"] = final
        return result

    return {"job_id": JOBS.start("finish", work).id}


@app.get("/api/v1/jobs/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job.public()


@app.get("/api/v1/meetings/{meeting_id}")
def get_meeting(meeting_id: int):
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return meeting


@app.patch("/api/v1/meetings/{meeting_id}")
def patch_meeting(meeting_id: int, payload: MeetingUpdate):
    if not db.get_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return db.update_meeting(
        meeting_id,
        title=payload.title,
        participants=payload.participants,
        agenda=payload.agenda,
        status=payload.status,
    )


@app.delete("/api/v1/meetings/{meeting_id}")
def remove_meeting(meeting_id: int):
    if not db.delete_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return {"deleted": True, "id": meeting_id}


@app.post("/api/v1/meetings/{meeting_id}/slack")
def send_meeting_slack(meeting_id: int, payload: SlackSendRequest | None = None):
    """슬랙 Incoming Webhook으로 회의 한 건을 보냅니다.

    주소는 환경변수 SLACK_WEBHOOK_URL입니다. 만드는 법은
    mcp_server/server.py와 backend/app/slack_export.py 맨 위 주석에 적혀 있습니다.
    """
    if not db.get_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    channel_id = payload.channel_id if payload else None
    try:
        return slack_export.post_meeting(meeting_id, channel_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/v1/slack/message")
def send_slack_message(payload: SlackMessageRequest):
    """회의 요약이 아니라 사용자가 쓴 글을 그대로 채널에 보냅니다."""
    try:
        return slack_export.post_text(payload.text, payload.channel_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _require_slack_editing() -> None:
    # TODO(로그인 도입 후): 채널 등록·삭제는 관리자 전용으로 바꿉니다.
    if not config.SLACK_WEB_CHANNELS:
        raise HTTPException(
            status_code=403,
            detail=tr(
                "웹에서 슬랙 채널을 바꾸는 기능이 꺼져 있습니다 (SLACK_WEB_CHANNELS=false).",
                "Changing Slack channels from the web is turned off (SLACK_WEB_CHANNELS=false).",
            ),
        )


@app.get("/api/v1/slack/channels")
def slack_channels():
    return {"channels": slack_export.list_channels(), "editable": config.SLACK_WEB_CHANNELS}


@app.post("/api/v1/slack/channels")
def add_slack_channel(payload: SlackChannelCreate):
    _require_slack_editing()
    try:
        return slack_export.add_channel(payload.name, payload.webhook_url)
    except ValueError as exc:
        status = 409 if isinstance(exc, db.DuplicateChannelError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@app.delete("/api/v1/slack/channels/{channel_id}")
def remove_slack_channel(channel_id: int):
    _require_slack_editing()
    if not db.delete_slack_channel(channel_id):
        raise HTTPException(status_code=404, detail="Slack channel not found")
    return {"deleted": True, "id": channel_id}


@app.post("/api/v1/chat")
def chat(payload: ChatRequest):
    if payload.meeting_id is not None and not db.get_meeting(payload.meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    try:
        return run_chat(
            question=payload.question.strip(),
            meeting_id=payload.meeting_id,
            session_id=payload.session_id or "default",
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_llm_detail(tr("LLM 챗봇 실패", "LLM chatbot failed"), exc)) from exc


_SESSION_ID = r"^[A-Za-z0-9_-]{1,64}$"


@app.get("/api/v1/chat/sessions")
def chat_sessions(limit: int = Query(50, ge=1, le=200)):
    """웹 사이드바의 대화 목록. 최근 대화부터, 제목은 첫 질문입니다."""
    return db.list_chat_sessions(limit)


@app.get("/api/v1/chat/{session_id}")
def chat_history(session_id: str = PathParam(..., pattern=_SESSION_ID), limit: int = Query(200, ge=1, le=1000)):
    return db.list_chat_messages(session_id, limit)


@app.post("/api/v1/chat/{session_id}/messages")
def add_chat_message(payload: ChatMessageCreate, session_id: str = PathParam(..., pattern=_SESSION_ID)):
    """슬래시 명령·/help·슬랙 결과처럼 LLM을 거치지 않은 메시지를 대화 기록에 남깁니다."""
    return db.add_chat_message(session_id, payload.role, payload.content)


@app.delete("/api/v1/chat/{session_id}")
def delete_chat(session_id: str = PathParam(..., pattern=_SESSION_ID)):
    deleted = db.delete_chat_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"deleted": deleted, "session_id": session_id}


@app.get("/api/v1/meetings/{meeting_id}/voices")
def meeting_voices(meeting_id: int):
    view = voice_engine.registration_view(meeting_id)
    if view is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return view


@app.post("/api/v1/meetings/{meeting_id}/voices")
async def enroll_voice(
    meeting_id: int,
    speaker: str = Form(...),
    file: UploadFile = File(...),
):
    data = await file.read()
    suffix = Path(file.filename or "voice.wav").suffix or ".wav"
    try:
        wav = load_audio_bytes_16k(data, suffix=suffix)
        return await run_in_threadpool(voice_engine.enroll, meeting_id, speaker, wav)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{tr('목소리 등록 실패', 'Voice enrollment failed')}: {exc}") from exc


@app.post("/api/v1/meetings/{meeting_id}/live")
async def live_utterance(meeting_id: int, file: UploadFile = File(...)):
    data = await file.read()
    suffix = Path(file.filename or "utterance.wav").suffix or ".wav"
    try:
        wav = load_audio_bytes_16k(data, suffix=suffix)
        return await run_in_threadpool(voice_engine.transcribe_live, meeting_id, wav)
    except ValueError as exc:
        status = 409 if isinstance(exc, voice_engine.NotReadyError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{tr('실시간 인식 실패', 'Live recognition failed')}: {exc}") from exc


@app.post("/api/v1/meetings/{meeting_id}/live/partial")
async def live_partial(meeting_id: int, file: UploadFile = File(...)):
    """아직 끝나지 않은 발화의 중간 인식. 화면 표시용이며 회의록에 저장하지 않습니다."""
    data = await file.read()
    suffix = Path(file.filename or "partial.wav").suffix or ".wav"
    try:
        wav = load_audio_bytes_16k(data, suffix=suffix)
        return await run_in_threadpool(voice_engine.transcribe_partial, meeting_id, wav)
    except ValueError as exc:
        status = 409 if isinstance(exc, voice_engine.NotReadyError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{tr('중간 인식 실패', 'Interim recognition failed')}: {exc}") from exc


def _check_can_finish(meeting_id: int) -> None:
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    view = voice_engine.registration_view(meeting_id)
    if not view or not view["ready"]:
        raise HTTPException(
            status_code=409,
            detail=tr("모든 참가자 목소리를 먼저 등록하세요.", "Enroll every participant's voice first."),
        )
    if not (meeting.get("transcript") or []):
        raise HTTPException(
            status_code=400,
            detail=tr(
                "인식된 발화가 없습니다. 회의를 진행한 뒤 종료하세요.",
                "No speech was recognized. Hold the meeting before ending it.",
            ),
        )


@app.post("/api/v1/meetings/{meeting_id}/finish")
def finish_meeting(meeting_id: int):
    _check_can_finish(meeting_id)
    # Final transcript: re-transcribe the saved live utterances with Qwen3-ASR (text only;
    # speakers and timestamps stay). If it fails, keep the live (Whisper) text and go on.
    try:
        final = final_asr.refine_transcript(meeting_id)
    except Exception as exc:  # noqa: BLE001
        print(f"[final-asr] failed, keeping live transcript: {exc}")
        final = {"status": "failed", "error": str(exc)[:300]}
    result = analyze(AnalyzeRequest(meeting_id=meeting_id))
    result["final_asr"] = final
    return result


@app.put("/api/v1/meetings/{meeting_id}/transcript")
def save_transcript(meeting_id: int, payload: TranscriptPayload):
    if meeting_id != payload.meeting_id:
        raise HTTPException(status_code=400, detail="meeting_id mismatch")
    if not db.get_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    utterances = [u.model_dump() for u in payload.utterances]
    # The old live audio clips belong to the old utterance numbers; drop them.
    final_asr.clear_live_clips(meeting_id)
    return db.update_meeting(
        meeting_id,
        transcript=utterances,
        status="transcribed",
    )


def main() -> None:
    import uvicorn

    uvicorn.run(
        "backend.app.main:app",
        host=config.BACKEND_HOST,
        port=config.BACKEND_PORT,
        reload=False,
    )


if __name__ == "__main__":
    main()
