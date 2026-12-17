"""회의 종료 후 최종 전사: 실시간(Whisper small) 발화를 Qwen3-ASR로 다시 받아 적습니다.

흐름
----
1. 실시간 회의 중 voice_engine.transcribe_live()가 확정된 발화마다 음성을
   data/voices/<회의>/live/<seq>.wav 로 저장합니다(save_live_clip).
2. 회의 종료(POST /finish) 때 refine_transcript()가 그 파일들을 ASR 서버
   POST /transcribe_clips 로 보냅니다. ASR 서버는 Qwen3-ASR 1.7B(Transformers)로 전사합니다.
3. 돌아온 글자로 각 발화의 text만 바꿉니다. 화자(speaker), 타임스탬프(timestamp), 순번(seq)은
   실시간 때 값을 그대로 둡니다. Whisper가 받아 적은 원래 글자는 live_text에 남겨 비교할 수 있습니다.

장치 녹음 회의(refine_capture)는 화자도 다시 정합니다: 녹음 원본을 pyannote로 나눈 뒤
실시간 라벨과 다수결로 맞춰 Speaker 1, 2…를 바로잡습니다(아래 "종료 후 화자 다시 나누기").

GPU 메모리 (LLM_PROVIDER=ollama일 때만 해당. 기본 openai면 LLM이 GPU를 쓰지 않음)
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
from datetime import datetime, timedelta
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
    return _post_job("/jobs/transcribe_clips", files, {"language": config.ASR_LANGUAGE}, report)


def _post_job(path: str, files: list, data: dict, report, limit_sec: float = 900) -> dict[str, Any]:
    """ASR 서버 작업 API(path)에 보내고, 끝날 때까지 진행률을 report(0..1, 문구)로 알립니다."""
    from shared.i18n import get_lang

    headers = {"X-Lang": get_lang()}
    start = httpx.post(
        f"{config.ASR_URL}{path}",
        files=files,
        data=data,
        headers=headers,
        timeout=300.0,
    )
    if start.status_code >= 400:
        try:
            detail = start.json().get("detail")
        except Exception:  # noqa: BLE001
            detail = start.text
        raise RuntimeError(f"ASR {start.status_code}: {str(detail)[:300]}")
    job_id = start.json()["job_id"]
    deadline = time.monotonic() + limit_sec
    while time.monotonic() < deadline:
        state = httpx.get(f"{config.ASR_URL}/jobs/{job_id}", headers=headers, timeout=15.0).json()
        report(state.get("progress", 0) / 100.0, state.get("message") or None)
        if state.get("status") == "done":
            return state["result"]
        if state.get("status") == "error":
            raise RuntimeError(f"ASR: {state.get('error')}")
        time.sleep(0.5)
    raise RuntimeError(f"ASR timed out ({limit_sec:.0f}s)")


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


# ── 장치 재생음 녹음의 최종 전사 ─────────────────────────────
#
# 장치 모드(system_capture.py)는 발화 조각을 Whisper 결과와 상관없이 먼저 저장합니다.
# 그래서 최종 전사는 회의록의 seq가 아니라 저장된 조각 전체(manifest)를 기준으로 합니다.
# Whisper가 실패해 seq가 없는 구간도 Qwen3가 받아 적고, 녹음 시간순으로 회의록을 다시 만듭니다.

CLIP_BATCH = 400  # Starlette의 multipart 기본 한도(파일 1000개)보다 작게 나눠 보냅니다


def _capture_lines(meeting: dict, manifests: list[dict]) -> set[int]:
    """현재 회의록에서 장치 녹음이 만든 줄의 seq (다시 만들 때 교체할 줄)."""
    live_seqs = {
        s["live"].get("seq")
        for m in manifests
        for s in m.get("segments", [])
        if s.get("live", {}).get("status") == "ok"
    }
    out = set()
    for u in meeting.get("transcript") or []:
        if u.get("segment") or u.get("seq") in live_seqs:
            out.add(u.get("seq"))
    return out


# ── 종료 후 화자 다시 나누기 (pyannote) ──────────────────────
#
# 실시간 번호(Speaker 1, 2…)는 발화 하나씩 보고 정해서, 짧은 발화가 다른 번호로 가거나
# 한 사람이 두 번호로 갈릴 수 있습니다. 회의가 끝나면 녹음 원본(device.wav) 전체를 pyannote로
# 다시 나누고, 조각마다 시간이 가장 많이 겹치는 pyannote 화자를 붙입니다.
# 이름은 다수결로 정합니다: pyannote 화자 하나에 속한 조각들의 실시간 라벨을 발화 길이로 세어
# 가장 많은 라벨을 씁니다. 등록된 사람의 실명이 유지되고, 녹음을 여러 번 나눠 했어도
# 같은 사람은 같은 이름으로 이어집니다. 마지막에 자동 번호를 첫 등장 순서대로 1부터 다시 매깁니다.


def diarize_captures(manifests: list[dict], report=None) -> dict[str, list[dict]]:
    """녹음(capture)마다 device.wav를 ASR 서버에서 화자분리합니다. {capture_id: [{speaker, start, end}]}"""
    say = report or (lambda fraction, message=None: None)
    targets = [m for m in manifests if (Path(m["_dir"]) / "device.wav").is_file() and m.get("segments")]
    out: dict[str, list[dict]] = {}
    for n, m in enumerate(targets):
        span = (lambda lo, hi: (lambda f, msg=None: say(lo + (hi - lo) * f, msg)))(
            n / len(targets), (n + 1) / len(targets)
        )
        with open(Path(m["_dir"]) / "device.wav", "rb") as f:
            body = _post_job("/jobs/diarize", [("file", ("device.wav", f, "audio/wav"))], {}, span, limit_sec=3600)
        out[m["capture_id"]] = list(body.get("segments") or [])
    return out


def _overlap_speaker(start: float, end: float, turns: list[dict]) -> str | None:
    """[start, end] 구간과 가장 오래 겹치는 pyannote 화자."""
    total: dict[str, float] = {}
    for t in turns:
        if t["end"] <= start:
            continue
        if t["start"] >= end:
            break  # turns are sorted by start
        overlap = min(end, t["end"]) - max(start, t["start"])
        if overlap > 0:
            total[t["speaker"]] = total.get(t["speaker"], 0.0) + overlap
    return max(total, key=total.get) if total else None


def relabel(items: list[dict], unknown: str) -> dict[str, str]:
    """items: 시간순 [{key, capture, dur, live, cluster}] → {key: 최종 화자}. 반환값과 함께
    item["final"]도 채웁니다. cluster가 없는 조각(pyannote가 말소리로 안 본 구간)은 실시간 라벨을 씁니다.

    같은 녹음 안의 두 pyannote 화자는 다른 사람이라 같은 이름을 줄 수 없습니다(더 긴 쪽이 가짐).
    다른 녹음끼리는 같은 이름을 가질 수 있어, 녹음을 나눠 해도 이름이 이어집니다.
    """
    clusters: dict[tuple[str, str], dict[str, Any]] = {}
    for it in items:
        if it["cluster"] is None:
            continue
        c = clusters.setdefault((it["capture"], it["cluster"]), {"dur": 0.0, "votes": {}})
        c["dur"] += it["dur"]
        if it["live"] and it["live"] != unknown:
            c["votes"][it["live"]] = c["votes"].get(it["live"], 0.0) + it["dur"]
    taken: dict[str, set[str]] = {}
    names: dict[tuple[str, str], str] = {}
    fresh = 0
    for key, c in sorted(clusters.items(), key=lambda kv: -kv[1]["dur"]):
        used = taken.setdefault(key[0], set())
        choice = next(
            (label for label, _ in sorted(c["votes"].items(), key=lambda kv: -kv[1]) if label not in used),
            None,
        )
        if choice is None:
            fresh += 1
            choice = f"\0new{fresh}"  # 실시간에 이름이 없던 사람: 아래에서 번호를 받습니다
        used.add(choice)
        names[key] = choice
    for it in items:
        it["final"] = names[(it["capture"], it["cluster"])] if it["cluster"] is not None else it["live"]

    # 자동 번호(와 새 사람)를 첫 등장 순서대로 1, 2, 3…
    renumber: dict[str, str] = {}
    for it in items:
        label = it["final"]
        if label and label not in renumber and (label.startswith("\0new") or db.auto_label_no(label) is not None):
            renumber[label] = db.auto_label(len(renumber) + 1)
    for it in items:
        it["final"] = renumber.get(it["final"], it["final"])
    return {it["key"]: it["final"] for it in items}


def _live_to_final(items: list[dict]) -> dict[str, str]:
    """auto_speakers 표 갱신용: 실시간 자동 라벨마다 가장 많이 옮겨 간 최종 라벨."""
    weight: dict[str, dict[str, float]] = {}
    for it in items:
        if it["live"] and db.auto_label_no(it["live"]) is not None and it["final"]:
            w = weight.setdefault(it["live"], {})
            w[it["final"]] = w.get(it["final"], 0.0) + it["dur"]
    return {live: max(w, key=w.get) for live, w in weight.items()}


def refine_capture(meeting_id: int, report=None) -> dict[str, Any]:
    from backend.app import system_capture, voice_engine
    from shared.i18n import tr

    meeting = db.get_meeting(meeting_id)
    if not meeting:
        return {"status": "skipped", "reason": "meeting not found"}
    manifests = system_capture.list_manifests(meeting_id)
    segments = []
    for m in manifests:
        folder = Path(m["_dir"])
        started = datetime.strptime(m["started_at"], "%Y-%m-%d %H:%M:%S")
        for s in m.get("segments", []):
            path = folder / s["file"]
            if path.is_file():
                segments.append((m, s, path, started))
    untranscribed = sum(1 for _, s, _, _ in segments if s.get("live", {}).get("status") != "ok")
    base = {"source": "device", "segments": len(segments), "untranscribed_live": untranscribed}
    if not segments:
        return {"status": "skipped", "reason": "no saved device audio", **base, "untranscribed": 0}
    if not config.FINAL_ASR:
        return {"status": "off", **base, "untranscribed": untranscribed}

    llm.unload_local_model()  # make room on the GPU for Qwen3
    t0 = time.perf_counter()

    # 1) pyannote로 화자 다시 나누기 (진행률 0~35%). 실패해도 실시간 라벨로 계속합니다.
    diar: dict[str, list[dict]] = {}
    diarize: dict[str, Any] = {"status": "off"}
    if config.FINAL_DIARIZE:
        try:
            diar = diarize_captures(
                manifests,
                (lambda f, msg=None: report(0.35 * f, msg)) if report is not None else None,
            )
            diarize = {"status": "ok", "turns": sum(len(v) for v in diar.values())}
        except Exception as exc:  # noqa: BLE001
            print(f"[final-asr] diarization failed, keeping live speakers: {exc}")
            diarize = {"status": "failed", "error": str(exc)[:300]}
    asr_lo = 0.35 if config.FINAL_DIARIZE else 0.0

    # 2) Qwen3로 다시 받아 적기 (진행률 35~100%)
    texts: dict[str, str] = {}
    body: dict[str, Any] = {}
    batches = [segments[i : i + CLIP_BATCH] for i in range(0, len(segments), CLIP_BATCH)]
    for n, batch in enumerate(batches):
        files = [
            ("clips", (f"{m['capture_id']}__{s['idx']}.wav", p.read_bytes(), "audio/wav"))
            for m, s, p, _ in batch
        ]
        if report is not None:
            span = (lambda lo, hi: (lambda f, msg=None: report(lo + (hi - lo) * f, msg)))(
                asr_lo + (1 - asr_lo) * n / len(batches), asr_lo + (1 - asr_lo) * (n + 1) / len(batches)
            )
            body = _post_clips_with_progress(files, span)
        else:
            response = httpx.post(
                f"{config.ASR_URL}/transcribe_clips", files=files,
                data={"language": config.ASR_LANGUAGE}, timeout=900.0,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"ASR {response.status_code}: {response.text[:300]}")
            body = response.json()
        for r in body.get("results", []):
            texts[Path(r["name"]).stem] = (r.get("text") or "").strip()

    keep_seqs = _capture_lines(meeting, manifests)
    others = [u for u in meeting.get("transcript") or [] if u.get("seq") not in keep_seqs]
    unknown = tr("미확인", "Unknown")
    kept = []
    changed = 0
    recovered = 0
    for m, s, path, started in segments:
        live = s.get("live") or {}
        live_text = (live.get("text") or "").strip() if live.get("status") == "ok" else ""
        final_text = texts.get(f"{m['capture_id']}__{s['idx']}", "")
        text = final_text or live_text
        if not text:
            continue  # noise or silence: neither model heard words
        if not live_text:
            recovered += 1
        elif final_text and final_text != live_text:
            changed += 1
        start_sec, end_sec = float(s["start_sec"]), float(s["end_sec"])
        turns = diar.get(m["capture_id"])
        kept.append({
            "key": f"{m['capture_id']}/{s['idx']}",
            "capture": m["capture_id"],
            "dur": max(end_sec - start_sec, 0.01),
            "live": live.get("speaker") if live.get("status") == "ok" else None,
            "cluster": _overlap_speaker(start_sec, end_sec, turns) if turns else None,
            "path": path,
            "row": {
                "text": text,
                "timestamp": (started + timedelta(seconds=start_sec)).strftime("%Y-%m-%d %H:%M:%S"),
                "live_text": live_text,
                "segment": f"{m['capture_id']}/{s['idx']}",
                "_order": (m.get("started_epoch", 0), start_sec),
            },
        })
    kept.sort(key=lambda it: it["row"]["_order"])

    # 3) 최종 화자: pyannote 묶음 + 실시간 라벨 다수결, 자동 번호는 첫 등장순으로 다시 매김
    relabel(kept, unknown)
    db.relabel_auto_speakers(meeting_id, _live_to_final(kept))
    for it in kept:
        if it["final"]:
            continue
        # 실시간 전사가 실패했고 pyannote도 말소리로 안 본 조각: 목소리 지문으로 직접 찾습니다.
        try:
            import soundfile as sf

            wav, _ = sf.read(str(it["path"]), dtype="float32")
            it["final"], _score = voice_engine.assign_speaker(meeting_id, wav, allow_new=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[final-asr] speaker match failed for {it['path'].name}: {exc}")
            it["final"] = unknown
    rebuilt = [dict(it["row"], speaker=it["final"]) for it in kept]
    if diarize.get("status") == "ok":
        diarize["speakers"] = len({it["final"] for it in kept})

    # Lines that did not come from the device recording (e.g. typed or mic lines) stay, in time order.
    merged = sorted(
        [dict(u, _order=(0, 0.0)) for u in others] + rebuilt,
        key=lambda u: (u.get("timestamp") or "", u["_order"]),
    )
    transcript = []
    for i, u in enumerate(merged, start=1):
        u.pop("_order", None)
        u["seq"] = i
        transcript.append(u)
    # 참가자 목록: 직접 적은 이름은 두고, 자동 번호는 지금 회의록에 있는 것으로 바꿉니다(이름 바꾸기 대상).
    participants = [p for p in meeting.get("participants") or [] if db.auto_label_no(p) is None]
    for u in transcript:
        name = u.get("speaker")
        if name and name != unknown and name not in participants:
            participants.append(name)
    db.update_meeting(meeting_id, transcript=transcript, participants=participants)
    missing = sum(1 for m, s, _, _ in segments if not texts.get(f"{m['capture_id']}__{s['idx']}"))
    return {
        "status": "ok",
        **base,
        "untranscribed": 0,
        "recovered": recovered,
        "no_words": missing,
        "audio_deleted": 0,
        "model": body.get("model"),
        "backend": body.get("backend"),
        "clips": len(segments),
        "changed": changed,
        "diarize": diarize,
        "transcribe_sec": round(time.perf_counter() - t0, 2),
        "total_sec": round(time.perf_counter() - t0, 2),
    }


def delete_capture_audio(meeting_id: int) -> int:
    """완전히 성공한 뒤에만: 원본(device.wav)과 조각을 지우고 manifest(종료 기록)만 남깁니다."""
    from backend.app import system_capture

    deleted = 0
    for m in system_capture.list_manifests(meeting_id):
        folder = Path(m["_dir"])
        for path in list(folder.rglob("*.wav")):
            path.unlink(missing_ok=True)
            deleted += 1
        seg_dir = folder / "segments"
        if seg_dir.is_dir() and not any(seg_dir.iterdir()):
            seg_dir.rmdir()
    return deleted
