"""회의 종료 후 최종 전사: 실시간(Whisper small) 발화를 Qwen3-ASR로 다시 받아 적습니다.

흐름
----
1. 실시간 회의 중 voice_engine.transcribe_live()가 확정된 발화마다 음성을
   data/voices/<회의>/live/<seq>.wav 로 저장합니다(save_live_clip).
2. 회의 종료(POST /finish) 때 refine_transcript()가 그 파일들을 ASR 서버
   POST /transcribe_clips 로 보냅니다. ASR 서버는 Qwen3-ASR 1.7B(Transformers)로 전사합니다.
3. 돌아온 글자로 각 발화의 text만 바꿉니다. 화자(speaker), 타임스탬프(timestamp), 순번(seq)은
   실시간 때 값을 그대로 둡니다. Whisper가 받아 적은 원래 글자는 live_text에 남겨 비교할 수 있습니다.

GPU 메모리
----------
8GB GPU에서는 Qwen3(약 4.7GB)와 Ollama gemma4:12b(약 6.5GB)가 함께 올라가지 못합니다.
그래서 Qwen3를 부르기 전에 Ollama 모델을 내리고(llm.unload_local_model), ASR 서버는
전사가 끝나면 Qwen3를 내립니다(ASR_KEEP_LOADED=false). 그다음 분석이 Ollama를 다시 올립니다.

실패하면(ASR 서버가 꺼짐, 모델 로드 실패 등) 실시간 글자를 그대로 두고 분석을 계속합니다.

음성 정리
---------
최종 전사가 성공하면 그 회의 폴더에서 목소리 등록 녹음(voice_profiles.audio_path)만 남기고
나머지 음성(문장 조각 등)을 지웁니다. 참가자 목소리를 필요 이상 디스크에 두지 않기 위해서입니다.
실패하면 다시 시도할 수 있게 남깁니다. KEEP_LIVE_AUDIO=true면 지우지 않습니다.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from shared import config, db, llm


def live_clip_dir(meeting_id: int) -> Path:
    return Path(config.VOICE_DIR) / str(meeting_id) / "live"


def live_clip_path(meeting_id: int, seq: int) -> Path:
    return live_clip_dir(meeting_id) / f"{int(seq):04d}.wav"


def save_live_clip(meeting_id: int, seq: int, wav: np.ndarray) -> None:
    import soundfile as sf

    path = live_clip_path(meeting_id, seq)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.asarray(wav, dtype=np.float32), 16000, subtype="PCM_16")


def clear_live_clips(meeting_id: int) -> None:
    """회의록을 통째로 바꿀 때(파일 업로드 등) 옛 발화 음성이 새 순번에 붙지 않게 지웁니다."""
    shutil.rmtree(live_clip_dir(meeting_id), ignore_errors=True)


def delete_audio_except_enrollment(meeting_id: int) -> int:
    """회의 폴더에서 목소리 등록 녹음만 남기고 모든 파일을 지웁니다. 지운 파일 수를 돌려줍니다."""
    folder = (Path(config.VOICE_DIR) / str(meeting_id)).resolve()
    if not folder.is_dir():
        return 0
    keep = set()
    for profile in db.list_voice_profiles(meeting_id):
        path = profile.get("audio_path")
        if path:
            keep.add(Path(path).resolve())
    deleted = 0
    for path in sorted(folder.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_file() and path.resolve() not in keep:
            path.unlink(missing_ok=True)
            deleted += 1
        elif path.is_dir() and not any(path.iterdir()):
            path.rmdir()  # empty folders left behind (e.g. live/)
    return deleted


def _post_clips_with_progress(files: list, report) -> dict[str, Any]:
    """ASR 서버의 작업 API로 보내고 진행률을 받아 옵니다. report(0..1, 문구)."""
    from shared.i18n import get_lang

    headers = {"X-Lang": get_lang()}
    start = httpx.post(
        f"{config.ASR_URL}/jobs/transcribe_clips",
        files=files,
        data={"language": config.ASR_LANGUAGE},
        headers=headers,
        timeout=120.0,
    )
    if start.status_code >= 400:
        try:
            detail = start.json().get("detail")
        except Exception:  # noqa: BLE001
            detail = start.text
        raise RuntimeError(f"ASR {start.status_code}: {str(detail)[:300]}")
    job_id = start.json()["job_id"]
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        state = httpx.get(f"{config.ASR_URL}/jobs/{job_id}", headers=headers, timeout=15.0).json()
        report(state.get("progress", 0) / 100.0, state.get("message") or None)
        if state.get("status") == "done":
            return state["result"]
        if state.get("status") == "error":
            raise RuntimeError(f"ASR: {state.get('error')}")
        time.sleep(0.5)
    raise RuntimeError("ASR timed out (900s)")


def refine_transcript(meeting_id: int, report=None) -> dict[str, Any]:
    """report(0..1, 문구)를 주면 진행률을 알립니다."""
    if not config.FINAL_ASR:
        return {"status": "off"}
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        return {"status": "skipped", "reason": "meeting not found"}
    transcript = list(meeting.get("transcript") or [])
    pairs = [(u, live_clip_path(meeting_id, u["seq"])) for u in transcript if u.get("seq") is not None]
    pairs = [(u, p) for u, p in pairs if p.is_file()]
    if not pairs:
        return {"status": "skipped", "reason": "no saved live audio"}

    llm.unload_local_model()  # make room on the GPU for Qwen3

    files = [("clips", (f"{u['seq']}.wav", p.read_bytes(), "audio/wav")) for u, p in pairs]
    t0 = time.perf_counter()
    if report is not None:
        body = _post_clips_with_progress(files, report)
    else:
        response = httpx.post(
            f"{config.ASR_URL}/transcribe_clips",
            files=files,
            data={"language": config.ASR_LANGUAGE},
            timeout=900.0,
        )
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except Exception:  # noqa: BLE001
                detail = response.text
            raise RuntimeError(f"ASR {response.status_code}: {str(detail)[:300]}")
        body = response.json()
    texts = {Path(r["name"]).stem: (r.get("text") or "").strip() for r in body.get("results", [])}

    changed = 0
    refined = []
    for u in transcript:
        new_text = texts.get(str(u.get("seq")))
        if new_text:
            item = dict(u)
            item.setdefault("live_text", u.get("text", ""))
            if new_text != u.get("text"):
                changed += 1
            item["text"] = new_text
            refined.append(item)
        else:
            refined.append(u)  # no clip or empty result: keep the live text
    db.update_meeting(meeting_id, transcript=refined)
    deleted = 0 if config.KEEP_LIVE_AUDIO else delete_audio_except_enrollment(meeting_id)
    return {
        "status": "ok",
        "audio_deleted": deleted,
        "model": body.get("model"),
        "backend": body.get("backend"),
        "clips": len(pairs),
        "changed": changed,
        "load_sec": body.get("load_sec"),
        "transcribe_sec": body.get("transcribe_sec"),
        "total_sec": round(time.perf_counter() - t0, 2),
    }
