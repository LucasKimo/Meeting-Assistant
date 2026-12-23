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
  POST /api/v1/chat                  검색 후 LLM 답변 (기본: OpenAI)
  POST /api/v1/meetings/{id}/slack   슬랙/Teams 채널로 보내기 (body.channel_id로 채널 선택)
  GET/POST/PUT/DELETE /api/v1/slack/channels  웹에서 등록한 슬랙·Teams 채널 (주소는 가려서 응답, kind로 구분, PUT은 이름·설명만)
  POST /api/v1/slack/message         직접 쓴 메시지를 채널로 보내기
  POST /api/v1/meetings/{id}/email   회의 요약을 이메일 한 통으로 (body.recipient_ids / addresses, backend/app/email_export.py)
  GET/POST/PUT/DELETE /api/v1/email/recipients  내 메일 주소록(추가·수정·삭제) + 메일 설정 상태
  POST /api/v1/auth/login · logout · password, GET/PATCH /api/v1/auth/me   로그인(backend/app/auth.py)
  /api/v1/asr/*                      로그인 확인 후 ASR 서버로 중계(backend/app/asr_proxy.py)
  ※ /health와 로그인 API 말고는 모두 로그인 필요. 상태를 바꾸는 요청은 X-Requested-With: meetcap 필요
  POST /api/v1/meetings/{id}/voices  목소리 임베딩 등록 (그 회의에서만)
  GET/POST/DELETE /api/v1/speakers   회의와 무관한 저장 화자 (POST /meetings의 speaker_ids로 연결)
  POST /api/v1/meetings/{id}/live    실시간 발화 (Whisper + 화자 매칭, 회의록에 저장)
  POST /api/v1/meetings/{id}/live/partial  말하는 도중 중간 인식 (저장 안 함)
  POST /api/v1/meetings/{id}/finish  회의 종료 후 분석 그래프 실행
  POST /api/v1/meetings/{id}/speakers/rename  Speaker 1 → 실명 (회의록·요약·액션·할 일까지)
  POST /api/v1/meetings/{id}/headline  한 줄 요약이 없는 예전 요약에 한 줄 요약 만들기
  GET/POST /api/v1/series            정기 회의 목록·생성, GET /series/{id} 상세(회차·할 일)
  GET /api/v1/meetings/{id}/task-changes  이번 회차의 변경 사항(근거 발언 포함)
  /api/v1/capture/*                  장치 재생음 녹음(Windows WASAPI loopback). 로컬 앱 요청만 받음
      GET devices(+inputs: 마이크) · POST {id}/start {device_index, mic_index?} · GET {id}/status · POST {id}/stop · POST {id}/finish · GET active

파일 전사(pyannote + Qwen3)는 ASR 프로세스(:8001)가 맡습니다.
웹 화면이 그 결과를 받아 이 서버의 회의록 저장 API로 SQLite에 넣습니다.
"""

from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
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
from backend.app import asr_proxy, auth, email_export, final_asr, slack_export, system_capture, task_tracking  # noqa: E402
from shared import config, db, llm  # noqa: E402
from shared.i18n import reset_lang, set_lang, tr  # noqa: E402
from shared.jobs import JobStore  # noqa: E402
from shared.schemas import (  # noqa: E402
    AnalyzeRequest,
    ChatMessageCreate,
    ChatRequest,
    EmailRecipientCreate,
    EmailSendRequest,
    HealthResponse,
    MeetingCreate,
    MeetingUpdate,
    SeriesCreate,
    SlackChannelCreate,
    SlackChannelUpdate,
    SlackMessageRequest,
    SlackSendRequest,
    SpeakerRename,
    TranscriptPayload,
)

KST = timezone(timedelta(hours=9))


# ── 계정별 분리 ──────────────────────────────────────────────
#
# 모든 데이터는 만든 계정 것이고, 다른 계정(사이트 관리자 포함)은 보지도 바꾸지도 못합니다.
#   · 목록·검색·챗봇은 _uid(request)의 것만 돌려줍니다.
#   · id가 주소에 들어가는 경로({meeting_id}, {series_id}, {profile_id}, /jobs/{job_id})는 아래
#     _guard_ids가 라우트보다 먼저 주인을 확인하고, 남의 것이면 "없음"과 똑같이 404로 답합니다
#     (그런 회의가 있는지조차 알 수 없게). 앱 전체 dependency라 새 경로를 더해도 자동으로 적용됩니다.
#   · 본문에 id가 들어가는 요청(분석, 챗봇, 회의 만들기의 저장 화자·정기 회의)은 각 라우트에서 확인합니다.

# 작업(job) id → 그 작업의 회의 id. 작업 진행률·결과도 회의 주인만 봅니다.
_JOB_MEETING: dict[str, int] = {}


def _uid(request: Request) -> int:
    """요청한 사람의 users.id. 로그인을 끈 개발 모드는 0(그 모드에서 만든 데이터끼리만 보임)."""
    user = getattr(request.state, "user", None) or {}
    return int(user.get("id") or 0)


def _int_param(request: Request, name: str) -> int | None:
    raw = request.path_params.get(name)
    try:
        return None if raw is None else int(raw)
    except (TypeError, ValueError):
        return None  # 숫자가 아니면 라우트의 검사(422)에 맡깁니다


def _guard_ids(request: Request) -> None:
    uid = _uid(request)
    meeting_id = _int_param(request, "meeting_id")
    if meeting_id is not None and not db.owns_meeting(meeting_id, uid):
        raise HTTPException(status_code=404, detail="Meeting not found")
    series_id = _int_param(request, "series_id")
    if series_id is not None and not db.owns_series(series_id, uid):
        raise HTTPException(status_code=404, detail=tr("정기 회의를 찾을 수 없습니다.", "Recurring meeting not found."))
    job_id = request.path_params.get("job_id")
    if job_id is not None and request.url.path.startswith("/api/v1/jobs/"):
        owner_meeting = _JOB_MEETING.get(str(job_id))
        if owner_meeting is None or not db.owns_meeting(owner_meeting, uid):
            raise HTTPException(status_code=404, detail="job not found")
    # {profile_id}(저장 화자)와 {channel_id}(채널)는 db 함수가 owner_id로 걸러 404를 냅니다.


app = FastAPI(
    title="류지 프로젝트 Backend",
    description="FastAPI + LangGraph meeting assistant API",
    version="2.0.0",
    dependencies=[Depends(_guard_ids)],
)
app.add_middleware(
    CORSMiddleware,
    # 로그인 쿠키를 쓰므로 아무 사이트나(*) 허용하지 않고 화면 주소만 허용합니다.
    allow_origins=config.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# 로그인·CSRF 검사(backend/app/auth.py). 아래 ui_language보다 먼저 등록해서 그 안쪽에서 돕니다
# (그래야 401·403 문구도 X-Lang 언어를 따릅니다).
app.middleware("http")(auth.auth_middleware)
app.include_router(auth.router)
app.include_router(asr_proxy.router)


JOBS = JobStore()
# 같은 회의의 종료/분석 작업이 이미 돌고 있으면 새로 띄우지 않고 그 작업 id를 돌려줍니다.
# (회의 종료를 두 번 눌러도 최종 전사·분석이 한 번만 돕니다.)
_RUNNING: dict[int, str] = {}


def _start_once(meeting_id: int, kind: str, work) -> str:
    current = _RUNNING.get(meeting_id)
    if current:
        job = JOBS.get(current)
        if job is not None and job.status == "running":
            return current
    job_id = JOBS.start(kind, work).id
    _RUNNING[meeting_id] = job_id
    _JOB_MEETING[job_id] = meeting_id
    return job_id

_NODE_LABELS = {
    "summarize": ("요약 작성 중", "Writing the summary"),
    "decisions": ("결정사항 정리 중", "Listing decisions"),
    "actions": ("할 일 정리 중", "Listing action items"),
    "track": ("지난 할 일과 비교 중", "Comparing with tracked tasks"),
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
    auth.bootstrap()
    if not config.AUTH_REQUIRED:
        print("[auth] WARNING: AUTH_REQUIRED=false — anyone who can reach this server can use it. Local development only.")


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
def create_meeting(payload: MeetingCreate, request: Request):
    uid = _uid(request)
    names: list[str] = []
    for raw in payload.participants:
        name = raw.strip()
        if name and name not in names:
            names.append(name)
    ids = list(dict.fromkeys(payload.speaker_ids))
    profiles = db.get_speaker_profiles(ids, uid)  # 남의 저장 화자는 "없음"으로 빠짐
    missing = sorted(set(ids) - {p["id"] for p in profiles})
    if missing:
        raise HTTPException(
            status_code=400,
            detail=tr(
                f"저장된 화자를 찾을 수 없습니다: {missing}. 화자 목록을 새로고침하세요.",
                f"Saved speaker not found: {missing}. Refresh the speaker list.",
            ),
        )
    # 회의록에 찍힐 이름. 이 회의 안에서 이름이 겹칠 때만 ID를 붙여 구분합니다.
    profile_names = [p["name"] for p in profiles]
    links: list[tuple[int, str]] = []
    for p in profiles:
        clash = p["name"] in names or profile_names.count(p["name"]) > 1
        label = f"{p['name']} ({p['speaker_key']})" if clash else p["name"]
        links.append((p["id"], label))
    participants = names + [label for _, label in links]
    if payload.series_id is not None and not db.owns_series(payload.series_id, uid):
        raise HTTPException(
            status_code=400,
            detail=tr("정기 회의를 찾을 수 없습니다. 목록을 새로고침하세요.", "Recurring meeting not found. Refresh the list."),
        )
    # 전원이 저장 화자면 등록할 목소리가 없으니 바로 시작할 수 있습니다.
    status = "voices_ready" if links and not names else "draft"
    return db.create_meeting(
        title=payload.title,
        participants=participants,
        agenda=payload.agenda,
        speaker_links=links,
        status=status,
        series_id=payload.series_id,
        owner_id=uid,
    )


@app.get("/api/v1/meetings")
def list_meetings(request: Request):
    """내 회의 목록. 가벼운 응답: 회의록(transcript)은 빼고 발화 수(utterance_count)만 넣습니다.
    회의록이 필요한 화면은 GET /api/v1/meetings/{id}로 한 건씩 받습니다."""
    meetings = db.list_meetings(_uid(request))
    for m in meetings:
        m["utterance_count"] = len(m.pop("transcript", None) or [])
        m["series"] = db.session_info(m)
    return meetings


@app.get("/api/v1/meetings/search/{query}")
def search(query: str, request: Request):
    return db.search_meetings(query, _uid(request))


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
def analyze_route(payload: AnalyzeRequest, request: Request):
    """본문의 meeting_id가 내 회의일 때만 분석합니다."""
    if not db.owns_meeting(payload.meeting_id, _uid(request)):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return analyze(payload)


def analyze(payload: AnalyzeRequest, report=None):
    """저장된 회의록으로 LangGraph를 끝까지 돌리고, 요약·결정·액션을 DB에 덮어씁니다.
    주인 확인은 부르는 쪽(라우트)이 먼저 합니다.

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

    # 정기 회의 회차면 같은 정기 회의의 할 일만 후보로 모읍니다(일반 회의는 None).
    tracking_ctx = task_tracking.build_context(meeting)
    try:
        result = run_meeting_analysis(
            meeting_id=payload.meeting_id,
            title=meeting.get("title", ""),
            transcript=meeting.get("transcript") or [],
            on_step=on_step,
            tracking_context=tracking_ctx,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_llm_detail(tr("회의 요약 실패", "Meeting summary failed"), exc)) from exc
    updated = db.update_meeting(
        payload.meeting_id,
        summary=result["summary"],
        headline=result.get("headline", ""),
        decisions=result["decisions"],
        action_items=result["action_items"],
        status="analyzed",
    )
    errors = list(result["errors"])
    tracking = None
    if tracking_ctx is not None and result.get("task_tracking") is not None:
        try:
            tracking = task_tracking.apply(tracking_ctx, result["task_tracking"])
        except task_tracking.StaleContext as exc:
            errors.append(f"task_tracking_skipped: {exc}")
        except Exception as exc:  # noqa: BLE001
            # 반영은 한 트랜잭션이라 실패하면 할 일 현재값·이력 모두 이전 상태 그대로입니다.
            errors.append(f"task_tracking_failed: {str(exc)[:200]}")
    updated["analysis_meta"] = {
        "engine": result["engine"],
        "accuracy_score": result["accuracy_score"],
        "errors": errors,
    }
    updated["task_tracking"] = tracking
    updated["series"] = db.session_info(updated)
    return updated


@app.post("/api/v1/jobs/analyze")
def start_analyze_job(payload: AnalyzeRequest, request: Request):
    """분석을 백그라운드에서 돌리고 job id를 돌려줍니다. 진행률은 GET /api/v1/jobs/{id}."""
    if not db.owns_meeting(payload.meeting_id, _uid(request)):
        raise HTTPException(status_code=404, detail="Meeting not found")

    def work(job):
        job.report(0, tr("회의 요약 준비 중…", "Preparing the meeting summary…"))
        return analyze(payload, report=job.span(0, 100))

    return {"job_id": _start_once(payload.meeting_id, "analyze", work)}


@app.post("/api/v1/jobs/finish/{meeting_id}")
def start_finish_job(meeting_id: int):
    """회의 종료(최종 전사 + 분석)를 백그라운드에서 돌립니다. 조건 검사는 바로 합니다."""
    _check_can_finish(meeting_id)

    return {"job_id": _start_once(meeting_id, "finish", lambda job: _finish_work(meeting_id, job))}


def _is_device_meeting(meeting: dict) -> bool:
    return (meeting or {}).get("audio_source") == "device"


def _device_segments(meeting_id: int) -> list[dict]:
    return [s for m in system_capture.list_manifests(meeting_id) for s in m.get("segments", [])]


def _finish_work(meeting_id: int, job):
    """최종 전사 → 분석. 장치 녹음이면 저장된 조각 전체를 기준으로 최종 전사를 합니다."""
    device = _is_device_meeting(db.get_meeting(meeting_id) or {})
    if device:
        will_refine = config.FINAL_ASR and bool(_device_segments(meeting_id))
    else:
        will_refine = config.FINAL_ASR and final_asr.live_clip_dir(meeting_id).is_dir()
    asr_end = 45 if will_refine else 0
    if will_refine:
        job.report(0, tr("최종 전사 준비 중…", "Preparing the final transcript…"))
    span = job.span(0, asr_end) if will_refine else None
    try:
        if device:
            final = final_asr.refine_capture(meeting_id, report=span)
        else:
            final = final_asr.refine_transcript(meeting_id, report=span)
    except Exception as exc:  # noqa: BLE001
        print(f"[final-asr] failed, keeping live transcript: {exc}")
        final = {"status": "failed", "error": str(exc)[:300]}
        if device:
            segs = _device_segments(meeting_id)
            final.update(
                source="device",
                segments=len(segs),
                untranscribed=sum(1 for x in segs if x.get("live", {}).get("status") != "ok"),
            )
    if not ((db.get_meeting(meeting_id) or {}).get("transcript") or []):
        raise RuntimeError(
            tr(
                "받아 적은 발화가 없습니다. 최종 전사를 다시 시도하세요. 녹음 파일은 보존했습니다.",
                "No words were transcribed. Retry the final transcript; the recording is kept.",
            )
            + (f" ({final.get('error')})" if final.get("error") else "")
        )
    result = analyze(AnalyzeRequest(meeting_id=meeting_id), report=job.span(asr_end, 100))
    result["final_asr"] = final
    if device:
        errors = (result.get("analysis_meta") or {}).get("errors") or []
        complete = final.get("status") == "ok" and not final.get("untranscribed") and not errors
        result["complete"] = complete
        result["capture"] = [
            {k: m.get(k) for k in ("capture_id", "state", "seconds", "error", "disconnected_at", "device")}
            | {"path": str(Path(m["_dir"]) / "device.wav")}
            for m in system_capture.list_manifests(meeting_id)
        ]
        if complete and not config.KEEP_LIVE_AUDIO:
            # 전부 성공했을 때만 원본·조각을 지웁니다(종료 기록인 manifest는 남김).
            final["audio_deleted"] = final_asr.delete_capture_audio(
                meeting_id
            ) + final_asr.delete_audio_except_enrollment(meeting_id)
    return result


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
    meeting["series"] = db.session_info(meeting)
    return meeting


@app.get("/api/v1/meetings/{meeting_id}/task-changes")
def meeting_task_changes(meeting_id: int):
    view = db.session_task_changes(meeting_id)
    if view is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return view


@app.get("/api/v1/series")
def list_series(request: Request):
    return db.list_series(_uid(request))


@app.post("/api/v1/series")
def create_series(payload: SeriesCreate, request: Request):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail=tr("이름을 입력하세요.", "Enter a name."))
    return db.create_series(name, payload.description.strip(), owner_id=_uid(request))


@app.get("/api/v1/series/{series_id}")
def series_detail(series_id: int):
    series = db.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail=tr("정기 회의를 찾을 수 없습니다.", "Recurring meeting not found."))
    tasks = db.list_series_tasks(series_id)
    return {
        **series,
        "sessions": db.list_series_sessions(series_id),
        "open_tasks": [t for t in tasks if t["status"] != "done"],
        "done_tasks": [t for t in tasks if t["status"] == "done"],
    }


@app.patch("/api/v1/meetings/{meeting_id}")
def patch_meeting(meeting_id: int, payload: MeetingUpdate):
    if not db.get_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    title = None
    if payload.title is not None:
        title = " ".join(payload.title.split())
        if not title:
            raise HTTPException(status_code=400, detail=tr("제목을 입력하세요.", "Enter a title."))
    # 참가자: 공백 정리, 빈 이름·같은 이름은 한 번만 (회의 만들 때와 같은 규칙)
    participants = None
    if payload.participants is not None:
        participants = []
        for raw in payload.participants:
            name = " ".join(raw.split())[:100]
            if name and name not in participants:
                participants.append(name)
    # Summary ▸ Edit: 앞뒤 공백을 지우고, 빈 결정·할 일 줄은 버립니다.
    decisions = None
    if payload.decisions is not None:
        decisions = [d.strip() for d in payload.decisions if d and d.strip()]
    action_items = None
    if payload.action_items is not None:
        action_items = []
        for a in payload.action_items:
            task = " ".join(a.task.split())
            if not task:
                continue
            item: dict = {"assignee": " ".join(a.assignee.split()) or None, "task": task}
            if a.due and a.due.strip():
                item["due"] = a.due.strip()
            if a.status:
                item["status"] = a.status
            action_items.append(item)
    return db.update_meeting(
        meeting_id,
        title=title,
        participants=participants,
        agenda=payload.agenda.strip() if payload.agenda is not None else None,
        status=payload.status,
        headline=" ".join(payload.headline.split()) if payload.headline is not None else None,
        summary=payload.summary.strip() if payload.summary is not None else None,
        decisions=decisions,
        action_items=action_items,
    )


@app.post("/api/v1/meetings/{meeting_id}/speakers/rename")
def rename_meeting_speakers(meeting_id: int, payload: SpeakerRename):
    """회의록의 화자 이름(Speaker 1 등)을 실명으로 바꿉니다. 요약·결정·액션·할 일 추적도 함께 바뀝니다."""
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    present = {str(u.get("speaker")) for u in meeting.get("transcript") or [] if u.get("speaker")}
    mapping: dict[str, str] = {}
    for old, new in payload.renames.items():
        new = " ".join(str(new).split())
        if not new:
            continue  # empty box: keep that speaker as is
        if len(new) > 50:
            raise HTTPException(status_code=400, detail=tr("이름은 50자 이하로 적으세요.", "Keep names to 50 characters or fewer."))
        if old not in present:
            raise HTTPException(
                status_code=400,
                detail=tr(f"회의록에 없는 화자입니다: {old}", f"No such speaker in the transcript: {old}"),
            )
        mapping[old] = new
    return db.rename_speakers(meeting_id, mapping)


@app.post("/api/v1/meetings/{meeting_id}/headline")
def make_meeting_headline(meeting_id: int):
    """요약은 있는데 한 줄 요약이 없는 회의(이 기능 전에 만든 요약)에 한 줄 요약을 만들어 저장합니다."""
    from backend.app.graph.nodes import make_headline

    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting.get("headline") or not (meeting.get("summary") or "").strip():
        return meeting
    try:
        headline = make_headline(meeting.get("title", ""), meeting["summary"])
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=_llm_detail(tr("한 줄 요약 실패", "One-line summary failed"), exc)
        ) from exc
    if not headline:
        raise HTTPException(status_code=502, detail=tr("한 줄 요약을 만들지 못했습니다.", "Could not write a one-line summary."))
    return db.update_meeting(meeting_id, headline=headline)


@app.delete("/api/v1/meetings/{meeting_id}")
def remove_meeting(meeting_id: int):
    system_capture.forget(meeting_id)  # stop a recording into it first
    if not db.delete_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return {"deleted": True, "id": meeting_id}


@app.post("/api/v1/meetings/{meeting_id}/slack")
def send_meeting_slack(meeting_id: int, request: Request, payload: SlackSendRequest | None = None):
    """회의 한 건을 고른 채널로 보냅니다(슬랙 Incoming Webhook 또는 Teams Workflows 웹훅).

    채널을 안 고르면 .env의 SLACK_WEBHOOK_URL(슬랙 기본 채널). 만드는 법은
    backend/app/slack_export.py · backend/app/teams_export.py 맨 위 주석에 적혀 있습니다.
    """
    if not db.get_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    channel_id = payload.channel_id if payload else None
    try:
        owner_id, is_admin = _owner(request)
        return slack_export.post_meeting(meeting_id, channel_id, owner_id=owner_id, is_admin=is_admin)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/v1/slack/message")
def send_slack_message(payload: SlackMessageRequest, request: Request):
    """회의 요약이 아니라 사용자가 쓴 글을 그대로 채널에 보냅니다."""
    try:
        owner_id, is_admin = _owner(request)
        return slack_export.post_text(payload.text, payload.channel_id, owner_id=owner_id, is_admin=is_admin)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _is_site_admin(request: Request) -> bool:
    """사이트 관리자(.env로 만든 첫 계정, MCP 토큰)면 True. 로그인을 끈 개발 모드도 True."""
    if not config.AUTH_REQUIRED:
        return True
    user = getattr(request.state, "user", None) or {}
    return bool(user.get("is_site_admin"))


def _owner(request: Request) -> tuple[int, bool]:
    """(요청한 사람의 users.id, 사이트 관리자인지). 채널은 이 id의 것만 다룹니다.
    로그인을 끈 개발 모드와 MCP 토큰은 id 0."""
    user = getattr(request.state, "user", None) or {}
    return int(user.get("id") or 0), _is_site_admin(request)


def _require_slack_editing() -> None:
    """채널 추가·삭제는 로그인한 누구나 자기 채널에 대해서만. SLACK_WEB_CHANNELS=false면 모두 막음."""
    if not config.SLACK_WEB_CHANNELS:
        raise HTTPException(
            status_code=403,
            detail=tr(
                "웹에서 채널을 바꾸는 기능이 꺼져 있습니다 (SLACK_WEB_CHANNELS=false).",
                "Changing channels from the web is turned off (SLACK_WEB_CHANNELS=false).",
            ),
        )


@app.get("/api/v1/slack/channels")
def slack_channels(request: Request):
    """요청한 사람의 채널만(관리자면 .env 기본 채널도). 남의 채널은 관리자에게도 안 보입니다."""
    owner_id, is_admin = _owner(request)
    return {
        "channels": slack_export.list_channels(owner_id, is_admin),
        "editable": config.SLACK_WEB_CHANNELS,
        "reason": None if config.SLACK_WEB_CHANNELS else "off",  # 못 바꾸는 이유
        "teams": config.TEAMS_ENABLED,  # false면 화면은 Slack 전용으로 보임
    }


@app.post("/api/v1/slack/channels")
def add_slack_channel(payload: SlackChannelCreate, request: Request):
    _require_slack_editing()
    owner_id, _ = _owner(request)
    try:
        return slack_export.add_channel(payload.name, payload.webhook_url, owner_id, payload.description)
    except ValueError as exc:
        status = 409 if isinstance(exc, db.DuplicateChannelError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@app.put("/api/v1/slack/channels/{channel_id}")
def edit_slack_channel(channel_id: int, payload: SlackChannelUpdate, request: Request):
    _require_slack_editing()
    owner_id, _ = _owner(request)
    try:
        updated = slack_export.update_channel(channel_id, owner_id, payload.name, payload.description)
    except ValueError as exc:
        status = 409 if isinstance(exc, db.DuplicateChannelError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    # 남의 채널 id도 "없음"(404)
    if updated is None:
        raise HTTPException(status_code=404, detail="Channel not found")
    return updated


@app.delete("/api/v1/slack/channels/{channel_id}")
def remove_slack_channel(channel_id: int, request: Request):
    _require_slack_editing()
    owner_id, _ = _owner(request)
    # 남의 채널 id도 "없음"(404)으로 답해, 그런 채널이 있는지조차 알 수 없게 합니다.
    if not slack_export.delete_channel(channel_id, owner_id):
        raise HTTPException(status_code=404, detail="Channel not found")
    return {"deleted": True, "id": channel_id}


# ── 회의 메일 (backend/app/email_export.py) ──────────────────


@app.post("/api/v1/meetings/{meeting_id}/email")
def send_meeting_email(meeting_id: int, payload: EmailSendRequest, request: Request):
    """회의 요약을 메일 한 통으로(받는 사람 모두 To). 남의 회의는 _guard_ids가 먼저 404로 막습니다."""
    owner_id, _ = _owner(request)
    try:
        return email_export.send_meeting(meeting_id, owner_id, payload.recipient_ids, payload.addresses)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except email_export.RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except ValueError as exc:  # NotConfigured 포함
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001  SMTP 실패(문구에 비밀값 없음)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/v1/email/recipients")
def email_recipients(request: Request):
    owner_id, _ = _owner(request)
    return {"recipients": db.list_email_recipients(owner_id), **email_export.status()}


@app.post("/api/v1/email/recipients")
def add_email_recipient(payload: EmailRecipientCreate, request: Request):
    owner_id, _ = _owner(request)
    try:
        return email_export.add_recipient(owner_id, payload.name, payload.address)
    except ValueError as exc:
        status = 409 if isinstance(exc, db.DuplicateRecipientError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@app.put("/api/v1/email/recipients/{recipient_id}")
def edit_email_recipient(recipient_id: int, payload: EmailRecipientCreate, request: Request):
    owner_id, _ = _owner(request)
    try:
        updated = email_export.update_recipient(owner_id, recipient_id, payload.name, payload.address)
    except ValueError as exc:
        status = 409 if isinstance(exc, db.DuplicateRecipientError) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    # 남의 주소 id도 "없음"(404)
    if updated is None:
        raise HTTPException(status_code=404, detail="Recipient not found")
    return updated


@app.delete("/api/v1/email/recipients/{recipient_id}")
def remove_email_recipient(recipient_id: int, request: Request):
    owner_id, _ = _owner(request)
    # 남의 주소 id도 "없음"(404)
    if not db.delete_email_recipient(recipient_id, owner_id):
        raise HTTPException(status_code=404, detail="Recipient not found")
    return {"deleted": True, "id": recipient_id}


@app.post("/api/v1/chat")
def chat(payload: ChatRequest, request: Request):
    uid = _uid(request)
    if payload.meeting_id is not None and not db.owns_meeting(payload.meeting_id, uid):
        raise HTTPException(status_code=404, detail="Meeting not found")
    try:
        return run_chat(
            question=payload.question.strip(),
            meeting_id=payload.meeting_id,
            session_id=payload.session_id or "default",
            owner_id=uid,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_llm_detail(tr("LLM 챗봇 실패", "LLM chatbot failed"), exc)) from exc


_SESSION_ID = r"^[A-Za-z0-9_-]{1,64}$"


@app.get("/api/v1/chat/sessions")
def chat_sessions(request: Request, limit: int = Query(50, ge=1, le=200)):
    """웹 사이드바의 내 대화 목록. 최근 대화부터, 제목은 첫 질문입니다."""
    return db.list_chat_sessions(_uid(request), limit)


@app.get("/api/v1/chat/{session_id}")
def chat_history(
    request: Request,
    session_id: str = PathParam(..., pattern=_SESSION_ID),
    limit: int = Query(200, ge=1, le=1000),
):
    return db.list_chat_messages(session_id, _uid(request), limit)


@app.post("/api/v1/chat/{session_id}/messages")
def add_chat_message(
    payload: ChatMessageCreate, request: Request, session_id: str = PathParam(..., pattern=_SESSION_ID)
):
    """슬래시 명령·/help·슬랙 결과처럼 LLM을 거치지 않은 메시지를 대화 기록에 남깁니다."""
    return db.add_chat_message(session_id, payload.role, payload.content, owner_id=_uid(request))


@app.delete("/api/v1/chat/{session_id}")
def delete_chat(request: Request, session_id: str = PathParam(..., pattern=_SESSION_ID)):
    deleted = db.delete_chat_session(session_id, _uid(request))
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"deleted": deleted, "session_id": session_id}


@app.get("/api/v1/speakers")
def list_speakers(request: Request):
    return db.list_speaker_profiles(_uid(request))


@app.get("/api/v1/speakers/prompt")
def speaker_prompt():
    """등록 때 읽을 안내 문장 (회의 없이 화자를 등록할 때 씁니다)."""
    return {"prompt": voice_engine.ENROLL_PROMPT}


@app.post("/api/v1/speakers", status_code=201)
async def create_speaker(
    request: Request,
    name: str = Form(...),
    speaker_key: str = Form(...),
    file: UploadFile = File(...),
):
    data = await file.read()
    suffix = Path(file.filename or "voice.wav").suffix or ".wav"
    try:
        wav = load_audio_bytes_16k(data, suffix=suffix)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=400,
            detail=tr(
                f"음성 파일을 읽지 못했습니다 ({exc}). WAV로 다시 녹음하거나 다른 파일을 고르세요.",
                f"Could not read the audio file ({exc}). Record again or choose a WAV file.",
            ),
        ) from exc
    try:
        return await run_in_threadpool(voice_engine.enroll_profile, name, speaker_key, wav, _uid(request))
    except db.DuplicateSpeakerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"{tr('화자 등록 실패', 'Speaker registration failed')}: {exc}"
        ) from exc


@app.delete("/api/v1/speakers/{profile_id}")
def delete_speaker(profile_id: int, request: Request):
    if not voice_engine.delete_profile(profile_id, _uid(request)):
        raise HTTPException(status_code=404, detail=tr("화자를 찾을 수 없습니다.", "Speaker not found."))
    return {"deleted": True, "id": profile_id}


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
    add: bool = Form(False),
):
    """add=true: 참가자가 아닌 새 이름이면 참가자로 더하고 등록합니다(이미 만든 회의에 사람 추가)."""
    data = await file.read()
    suffix = Path(file.filename or "voice.wav").suffix or ".wav"
    try:
        wav = load_audio_bytes_16k(data, suffix=suffix)
        return await run_in_threadpool(voice_engine.enroll, meeting_id, speaker, wav, add)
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
    if _is_device_meeting(meeting):
        # 장치 재생음(강의·통화): 등록되지 않은 화자는 미확인으로 남기므로 전원 등록이 필요 없습니다.
        # Whisper가 전부 실패했어도 저장된 조각이 있으면 최종 전사로 받아 적을 수 있습니다.
        if _device_segments(meeting_id) or (meeting.get("transcript") or []):
            return
        raise HTTPException(
            status_code=400,
            detail=tr("녹음된 말소리가 없습니다.", "No speech was recorded."),
        )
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
    # 회차의 변경 기록은 옛 발언 번호를 근거로 가리키므로 지우고, 재분석 때 다시 만듭니다.
    task_tracking.drop_session(meeting_id)
    return db.update_meeting(
        meeting_id,
        transcript=utterances,
        status="transcribed",
    )


# ── 장치 재생음 녹음 (Windows WASAPI loopback) ────────────────
#
# 녹음 시작은 이 PC의 스피커·헤드셋 소리를 받는 일이라, 같은 PC의 신뢰하는 앱만 부를 수 있게 합니다.
#   1) 접속한 주소가 loopback(127.0.0.1, ::1)  — 다른 PC에서 온 요청 차단
#   2) Host가 localhost/127.0.0.1/[::1]         — DNS rebinding 차단
#   3) Origin이 있으면 CAPTURE_ALLOWED_ORIGINS 안 — 다른 웹사이트의 fetch 차단
#   4) X-Meeting-Capture: 1 헤더                 — 단순 form POST(사전 확인 없이 가는 요청) 차단
# Vite 개발 서버 프록시를 거치면 접속 주소는 127.0.0.1, Host는 127.0.0.1:<백엔드 포트>로 바뀌고,
# Origin은 브라우저가 보낸 화면 주소(http://localhost:5180)가 그대로 옵니다.
# CORS가 *라서 브라우저 쪽 차단에 기대지 않고 서버가 직접 검사합니다.

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_FINISH_LOCK = threading.Lock()


def _host_name(host: str) -> str:
    host = (host or "").strip().lower()
    if host.startswith("["):  # [::1]:8000
        return host[1 : host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def require_local_app(request: Request) -> None:
    client = request.client.host if request.client else ""
    if not (client == "::1" or client.startswith("127.")):
        raise HTTPException(
            status_code=403,
            detail=tr("이 PC에서 실행한 앱만 녹음을 제어할 수 있습니다.", "Only apps on this PC can control recording."),
        )
    if _host_name(request.headers.get("host", "")) not in _LOCAL_HOSTS:
        raise HTTPException(status_code=403, detail=tr("허용되지 않은 Host입니다.", "Host not allowed."))
    origin = (request.headers.get("origin") or "").rstrip("/")
    if origin and origin not in config.CAPTURE_ALLOWED_ORIGINS:
        raise HTTPException(
            status_code=403,
            detail=tr(f"허용되지 않은 화면 주소입니다: {origin}", f"Origin not allowed: {origin}"),
        )
    if request.headers.get("x-meeting-capture") != "1":
        raise HTTPException(
            status_code=403, detail=tr("녹음 제어 헤더가 없습니다.", "Missing the recording-control header.")
        )


_local = [Depends(require_local_app)]


@app.get("/api/v1/capture/devices", dependencies=_local)
def capture_devices():
    return system_capture.availability()


@app.get("/api/v1/capture/active", dependencies=_local)
def capture_active(request: Request):
    """이 PC에서 녹음 중인지. 다른 계정의 녹음이면 회의 id는 알려주지 않습니다."""
    session = system_capture.active()
    mine = session is not None and db.owns_meeting(session.meeting_id, _uid(request))
    return {"active": session is not None, "meeting_id": session.meeting_id if mine else None}


@app.post("/api/v1/capture/{meeting_id}/start", dependencies=_local)
def capture_start(meeting_id: int, request: Request, payload: dict = Body(default={})):
    if not db.get_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    info = system_capture.availability()
    if not info["available"]:
        raise HTTPException(status_code=400, detail=info["reason"])
    devices = {d["index"]: d for d in info["devices"]}
    index = payload.get("device_index")
    if index is None:
        index = next((d["index"] for d in info["devices"] if d["default"]), info["devices"][0]["index"])
    if index not in devices:
        raise HTTPException(
            status_code=400,
            detail=tr("출력 장치를 찾을 수 없습니다. 목록을 새로고침하세요.", "Output device not found. Refresh the list."),
        )
    # 온라인 회의에서 내 목소리도 남기려면 마이크를 함께 엽니다(두 소리를 섞어 한 녹음으로).
    mic_index = payload.get("mic_index")
    if mic_index is not None and mic_index not in {d["index"] for d in info.get("inputs") or []}:
        raise HTTPException(
            status_code=400,
            detail=tr("마이크를 찾을 수 없습니다. 목록을 새로고침하세요.", "Microphone not found. Refresh the list."),
        )
    try:
        session = system_capture.start(meeting_id, int(index), None if mic_index is None else int(mic_index))
    except system_capture.BusyError as exc:
        busy = system_capture.active()
        if busy is not None and not db.owns_meeting(busy.meeting_id, _uid(request)):
            # 다른 계정의 녹음: 그 회의 번호는 알려주지 않습니다.
            raise HTTPException(
                status_code=409,
                detail=tr(
                    "다른 계정이 이 PC에서 장치 재생음을 녹음하고 있습니다. 끝난 뒤에 다시 시도하세요.",
                    "Another account is recording device audio on this PC. Try again when it ends.",
                ),
            ) from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"{tr('장치를 열지 못했습니다', 'Could not open the device')}: {exc}"
        ) from exc
    db.update_meeting(meeting_id, audio_source="device")
    return session.status()


@app.get("/api/v1/capture/{meeting_id}/status", dependencies=_local)
def capture_status(meeting_id: int, since_seq: int | None = None):
    """웹이 녹음 중 0.5초마다 부릅니다. 이 호출이 끊기면 30초 뒤 녹음을 멈춥니다(탭 닫힘)."""
    session = system_capture.session_for(meeting_id)
    if session is None:
        return {"active": False, "meeting_id": meeting_id, "state": None}
    return session.status(since_seq)


@app.post("/api/v1/capture/{meeting_id}/stop", dependencies=_local)
def capture_stop(meeting_id: int):
    """남은 오디오까지 저장하고 파일을 닫은 뒤 돌아옵니다."""
    result = system_capture.stop(meeting_id)
    if result is None:
        raise HTTPException(
            status_code=404, detail=tr("이 회의의 장치 녹음이 없습니다.", "No device recording for this meeting.")
        )
    return result


def _record_finish(folder: Path, job_id: str, status: str) -> None:
    import json

    try:
        data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        current = data.get("finish") or {}
        if status == "running" and current.get("job_id") == job_id:
            return  # the job already finished and recorded done/error
        data["finish"] = {"job_id": job_id, "status": status}
        system_capture.write_manifest(folder, data)
    except Exception as exc:  # noqa: BLE001
        print(f"[capture] could not record the finish job: {exc}")


@app.post("/api/v1/capture/{meeting_id}/finish", dependencies=_local)
def capture_finish(meeting_id: int, payload: dict = Body(default={})):
    """녹음 중이면 멈춰 저장을 확인한 뒤, 회의 종료(최종 전사 + 분석)를 한 번만 시작합니다.

    같은 녹음으로 다시 부르면(중복 클릭·재시도·완료 후 재클릭) 이미 시작한 작업의 id를 돌려줍니다.
    이전 작업이 실패했거나 최종 전사가 실패했을 때만 {"retry": true}로 새로 시작합니다.
    """
    retry = bool(payload.get("retry"))
    with _FINISH_LOCK:
        saved = system_capture.stop(meeting_id)
        if saved is not None and not saved["saved"]:
            raise HTTPException(
                status_code=500,
                detail=tr(
                    f"녹음 저장 실패: {saved.get('error')}. 저장된 부분은 보존했습니다: {saved.get('path')}",
                    f"Saving the recording failed: {saved.get('error')}. What was saved is kept: {saved.get('path')}",
                ),
            )
        manifests = system_capture.list_manifests(meeting_id)
        if not manifests:
            raise HTTPException(
                status_code=404, detail=tr("이 회의의 장치 녹음이 없습니다.", "No device recording for this meeting.")
            )
        latest = manifests[-1]
        record = latest.get("finish") or {}
        job = JOBS.get(record.get("job_id") or "")
        if job is not None:
            result = job.result or {}
            failed = job.status == "error" or (
                job.status == "done"
                and (((result.get("final_asr") or {}).get("status") == "failed") or result.get("complete") is False)
            )
            if job.status == "running" or not (retry and failed):
                return {"job_id": job.id, "saved": saved, "reused": True}
        elif record.get("status") == "done" and not retry:
            # 백엔드를 다시 켠 뒤: 작업 기록은 메모리에서 사라졌지만 이미 끝난 녹음입니다.
            return {"job_id": None, "already_finished": True, "saved": saved}
        _check_can_finish(meeting_id)
        folder = Path(latest["_dir"])

        def work(job):
            try:
                result = _finish_work(meeting_id, job)
            except Exception:
                _record_finish(folder, job.id, "error")
                raise
            _record_finish(folder, job.id, "done")
            return result

        job_id = _start_once(meeting_id, "finish", work)
        _record_finish(folder, job_id, "running")
        return {"job_id": job_id, "saved": saved, "reused": False}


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
