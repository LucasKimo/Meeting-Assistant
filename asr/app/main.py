"""ASR FastAPI. 오디오 파일을 화자 구간 + 문장으로 바꿉니다.

이 프로세스는 Backend(:8000)와 따로 뜹니다. 기본 포트는 8001입니다.
모델을 기동 시점에 올리지 않는 이유와 pyannote/Qwen3의 역할 분담은
core/models.py, services/pipeline.py 맨 위 주석에 있습니다.

POST /transcribe
  파일 → 16kHz 모노 → pyannote 화자분리 → 구간마다 Qwen3 전사.
text_hint가 있으면 모델을 부르지 않고, 붙여 넣은 회의록 텍스트를 발화로 파싱합니다.
GPU나 HF 토큰이 없을 때의 실습 경로입니다.

POST /jobs/diarize
  파일 → pyannote 화자 구간만(글자 없음). 장치 녹음 회의 종료 때 화자 번호를 바로잡는 데 씁니다.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Must run before anything imports transformers / huggingface_hub (see qwen_env.py).
from asr.app.core import qwen_env  # noqa: E402

QWEN_LIBS_ACTIVE = qwen_env.activate()

from asr.app.core import models as model_hub  # noqa: E402
from asr.app.services import pipeline as asr_pipeline  # noqa: E402
from asr.app.services.audio_utils import load_audio_bytes_16k  # noqa: E402
from shared import config  # noqa: E402
from shared.i18n import reset_lang, set_lang, tr  # noqa: E402
from shared.jobs import JobStore  # noqa: E402
from shared.schemas import HealthResponse, TranscribeResponse, Utterance  # noqa: E402

KST = timezone(timedelta(hours=9))

app = FastAPI(
    title="류지 프로젝트 ASR",
    description="Qwen3 ASR + pyannote speaker diarization",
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


@app.middleware("http")
async def ui_language(request, call_next):
    token = set_lang(request.headers.get("x-lang") or request.query_params.get("lang"))
    try:
        return await call_next(request)
    finally:
        reset_lang(token)


@app.on_event("startup")
def on_startup() -> None:
    from shared import quiet_logs

    quiet_logs.install()  # hide the 0.5 s progress polling from the access log
    # 지연 로드: 첫 /transcribe 때 모델 로드 (기동 속도/메모리 절약)
    # 즉시 로드하려면: ASR_WARMUP=true
    import os

    if os.getenv("ASR_WARMUP", "false").lower() in {"1", "true", "yes"}:
        try:
            model_hub.warmup()
        except Exception as exc:  # noqa: BLE001
            print(f"[ASR] warmup failed (will retry on request): {exc}")


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    status = model_hub.model_status()
    return HealthResponse(
        status="ok",
        service="asr",
        time=datetime.now(KST),
        details=status,
    )


@app.post("/warmup")
def warmup():
    try:
        return model_hub.warmup()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/transcribe", response_model=TranscribeResponse)
async def transcribe(
    file: Optional[UploadFile] = File(None),
    text_hint: str = Form(""),
):
    """
    오디오 파일 → pyannote 화자분리 → Qwen3 세그먼트 ASR.

    text_hint 가 있으면 모델 없이 수동 파싱(회의록 붙여넣기용 보조 경로).
    """
    if text_hint.strip():
        utterances = []
        for i, line in enumerate(text_hint.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            if ":" in line:
                speaker, text = line.split(":", 1)
            else:
                speaker, text = f"SPEAKER_{(i - 1) % 3:02d}", line
            utterances.append(
                Utterance(seq=i, speaker=speaker.strip(), text=text.strip())
            )
        return TranscribeResponse(
            utterances=utterances,
            mode="text_hint",
            message="텍스트 힌트를 발화로 변환했습니다 (모델 미사용).",
            segment_count=len(utterances),
        )

    if file is None or not file.filename:
        raise HTTPException(status_code=400, detail="audio file 이 필요합니다.")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="빈 파일입니다.")

    # Unique name inside UPLOAD_DIR (an uploaded name like "../../x" must not escape it, and two
    # uploads with the same name must not overwrite each other). Only the extension is kept.
    import uuid

    suffix = Path(file.filename).suffix.lower()[:10] or ".wav"
    dest = config.UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"
    dest.write_bytes(data)

    try:
        # Heavy GPU work runs in a worker thread so the server keeps answering /health etc.
        result = await run_in_threadpool(asr_pipeline.transcribe_file, str(dest))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        model_hub.release_if_idle()
        # The uploaded copy is not needed after transcription (the user still has the original).
        dest.unlink(missing_ok=True)

    return TranscribeResponse(
        utterances=[Utterance(**u) for u in result["utterances"]],
        mode=result["mode"],
        message=result["message"],
        segment_count=result["segment_count"],
    )


async def _save_upload(file: Optional[UploadFile]) -> Path:
    if file is None or not file.filename:
        raise HTTPException(status_code=400, detail=tr("오디오 파일이 필요합니다.", "An audio file is required."))
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail=tr("빈 파일입니다.", "The file is empty."))
    import uuid

    suffix = Path(file.filename).suffix.lower()[:10] or ".wav"
    dest = config.UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"
    dest.write_bytes(data)
    return dest


def _transcribe_job(job, dest: Path) -> dict:
    try:
        result = asr_pipeline.transcribe_file(str(dest), report=lambda p, m=None: job.report(p, m))
        job.report(99, tr("마무리 중…", "Finishing…"))
        return {
            "utterances": [Utterance(**u).model_dump() for u in result["utterances"]],
            "mode": result["mode"],
            "message": result["message"],
            "segment_count": result["segment_count"],
        }
    finally:
        model_hub.release_if_idle()
        dest.unlink(missing_ok=True)


@app.post("/jobs/transcribe")
async def start_transcribe_job(file: Optional[UploadFile] = File(None)):
    """POST /transcribe와 같은 일을 백그라운드에서 하고, 진행률은 GET /jobs/{id}로 알려 줍니다."""
    dest = await _save_upload(file)
    job = JOBS.start("transcribe", _transcribe_job, dest)
    return {"job_id": job.id}


def _diarize_job(job, dest: Path) -> dict:
    """화자분리만 합니다(글자 없음). 장치 녹음 회의를 끝낼 때 원본 device.wav의 화자 번호를 바로잡는 용도."""
    try:
        job.report(1, tr("화자분리 모델 준비 중…", "Preparing the diarization model…"))
        wav = asr_pipeline.load_audio_16k(str(dest))
        model_hub.get_diarizer()
        segments = asr_pipeline.diarize_segments(
            wav, on_fraction=lambda f: job.report(5 + 93 * f, tr("화자를 나누는 중…", "Splitting speakers…"))
        )
        return {"segments": segments, "seconds": round(wav.size / 16000.0, 2)}
    finally:
        model_hub.release_if_idle()
        dest.unlink(missing_ok=True)


@app.post("/jobs/diarize")
async def start_diarize_job(file: Optional[UploadFile] = File(None)):
    """오디오 파일 → pyannote 화자 구간 [{speaker, start, end}]. 진행률은 GET /jobs/{id}."""
    dest = await _save_upload(file)
    job = JOBS.start("diarize", _diarize_job, dest)
    return {"job_id": job.id}


@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job.public()


async def _read_clips(clips: list[UploadFile]) -> tuple[list[str], list[tuple]]:
    if not clips:
        raise HTTPException(status_code=400, detail="clips가 비어 있습니다.")
    if len(clips) > 2000:
        raise HTTPException(status_code=400, detail="조각이 너무 많습니다 (최대 2000개).")
    names: list[str] = []
    chunks: list[tuple] = []
    for clip in clips:
        data = await clip.read()
        if not data:
            continue
        suffix = Path(clip.filename or "clip.wav").suffix or ".wav"
        try:
            wav = load_audio_bytes_16k(data, suffix=suffix)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"{clip.filename}: {exc}") from exc
        if wav.size < 1600:  # < 0.1 s
            continue
        names.append(Path(clip.filename or "").name)
        chunks.append((wav, 16000))
    return names, chunks


def _clips_job(job, names: list[str], chunks: list[tuple], language: str | None) -> dict:
    import time

    loaded_before = model_hub.model_status()["asr_loaded"]
    t0 = time.perf_counter()

    def on_asr(stage: str, fraction: float) -> None:
        if stage == "load":
            job.report(30 * fraction, tr("Qwen3-ASR 모델 불러오는 중…", "Loading Qwen3-ASR…"))
        else:
            done = round(fraction * len(chunks))
            job.report(30 + 68 * fraction, tr(f"받아 적는 중… ({done}/{len(chunks)})", f"Transcribing… ({done}/{len(chunks)})"))

    try:
        texts = model_hub.transcribe_audio(chunks, language, on_progress=on_asr)
    finally:
        total = round(time.perf_counter() - t0, 2)
        status = model_hub.model_status()
        model_hub.release_if_idle()
    load_sec = 0.0 if loaded_before else (status.get("asr_last_load_sec") or 0.0)
    return {
        "model": config.ASR_MODEL_PATH,
        "backend": config.ASR_BACKEND,
        "results": [{"name": n, "text": t} for n, t in zip(names, texts)],
        "load_sec": load_sec,
        "transcribe_sec": round(max(total - load_sec, 0.0), 2),
    }


@app.post("/jobs/transcribe_clips")
async def start_clips_job(clips: list[UploadFile] = File(...), language: str = Form("")):
    names, chunks = await _read_clips(clips)
    job = JOBS.start("transcribe_clips", _clips_job, names, chunks, language or None)
    return {"job_id": job.id}


@app.post("/transcribe_clips")
async def transcribe_clips(clips: list[UploadFile] = File(...), language: str = Form("")):
    """이미 화자가 정해진 짧은 음성 조각 여러 개를 Qwen3로 받아 적습니다.

    Backend가 회의 종료 때 실시간 발화마다 저장해 둔 음성을 보냅니다. 조각 순서와 파일 이름을
    그대로 돌려주므로, 화자·타임스탬프는 Backend가 원래 값을 유지합니다.
    """
    import time

    if not clips:
        raise HTTPException(status_code=400, detail="clips가 비어 있습니다.")
    if len(clips) > 2000:
        raise HTTPException(status_code=400, detail="조각이 너무 많습니다 (최대 2000개).")
    names: list[str] = []
    chunks: list[tuple] = []
    for clip in clips:
        data = await clip.read()
        if not data:
            continue
        suffix = Path(clip.filename or "clip.wav").suffix or ".wav"
        try:
            wav = load_audio_bytes_16k(data, suffix=suffix)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"{clip.filename}: {exc}") from exc
        if wav.size < 1600:  # < 0.1 s
            continue
        names.append(Path(clip.filename or "").name)
        chunks.append((wav, 16000))

    loaded_before = model_hub.model_status()["asr_loaded"]
    t0 = time.perf_counter()
    try:
        texts = await run_in_threadpool(model_hub.transcribe_audio, chunks, language or None)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        total = round(time.perf_counter() - t0, 2)
        status = model_hub.model_status()
        model_hub.release_if_idle()
    load_sec = 0.0 if loaded_before else (status.get("asr_last_load_sec") or 0.0)
    return {
        "model": config.ASR_MODEL_PATH,
        "backend": config.ASR_BACKEND,
        "results": [{"name": n, "text": t} for n, t in zip(names, texts)],
        "load_sec": load_sec,
        "transcribe_sec": round(max(total - load_sec, 0.0), 2),
    }


def main() -> None:
    import uvicorn

    uvicorn.run(
        "asr.app.main:app",
        host=config.ASR_HOST,
        port=config.ASR_PORT,
        reload=False,
    )


if __name__ == "__main__":
    main()
