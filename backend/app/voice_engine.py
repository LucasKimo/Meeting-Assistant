"""실시간 회의용 화자 이름 맞추기 + 문장 인식.

업로드 파일 파이프라인(asr/app/services/pipeline.py)과 하는 일이 다릅니다.
  - 파일 경로: pyannote가 SPEAKER_00처럼 '서로 다른 사람'만 나눕니다. 실명을 모릅니다.
  - 이 파일: 회의 전에 사람마다 목소리를 등록해 두고, 말할 때마다 그 이름에 맞춥니다.
    글자는 Qwen3가 아니라 로컬 Whisper가 만듭니다. 말이 끊길 때마다 화면에 바로 올리기 위해서입니다.

이론 — 목소리 임베딩과 코사인 유사도
------------------------------------
임베딩 모델(WeSpeaker 계열, pyannote의 PretrainedSpeakerEmbedding)은
파형을 고정 길이 숫자 벡터로 바꿉니다. 이 벡터가 그 사람의 목소리 지문입니다.
문장 내용이 달라도, 같은 사람이면 벡터의 방향이 비슷하게 나오도록 학습되어 있습니다.

등록(enroll) 때 그 벡터를 SQLite voice_profiles에 저장합니다.
실시간 구간이 들어오면 같은 모델로 벡터를 만들고, 등록분과 코사인 유사도를 잽니다.

  코사인 유사도 = (A · B) / (|A| |B|)
  같은 방향이면 1에 가깝고, 직각이면 0, 반대 방향이면 -1입니다.
  embed_wave()가 이미 길이를 1로 맞춰 두므로 비교는 방향만 봅니다.

가장 높은 점수가 SPEAKER_MATCH_THRESHOLD(기본 0.5)보다 낮으면 등록된 사람이 아닙니다.
그때는 assign_speaker()가 자동 화자(auto_speakers 표)의 평균 지문과 비교해
같은 사람이면 그 번호(Speaker 1, 2…)를, 처음 듣는 목소리면 새 번호를 붙입니다.
짧은 발화("네")는 지문이 불안정해서 새 번호를 만들지 않고, 지문조차 못 만들면 "미확인"입니다.
회의가 끝나면 final_asr.py가 pyannote로 다시 나눠 번호를 바로잡습니다.
임계값을 낮추면 다른 사람을 그 이름으로 붙일 위험이 커지고,
높이면 본인인데도 미확인이 늘어납니다.

Whisper는 소음·무음에서 같은 구절을 반복하거나
"시청해 주셔서 감사합니다" 같은 환각 문장을 만들 수 있습니다.
_usable_text()가 그 문장을 비워, 회의록에 들어가지 않게 합니다.
"""

from __future__ import annotations

import re
import threading
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from shared import config, db
from shared.i18n import tr
from shared.prompts import ENROLL_PROMPT

class NotReadyError(ValueError):
    """참가자 목소리 등록이 끝나지 않았을 때 (API는 409)."""


_lock = threading.Lock()
# 모델 추론은 한 번에 하나씩. 중간 인식(partial)과 확정 인식이 동시에 GPU를 쓰지 않게 합니다.
_infer_lock = threading.Lock()
_embedder: Any = None
_whisper: Any = None

_HALLUCINATIONS = (
    "시청해 주셔서 감사합니다",
    "구독과 좋아요",
    "한글자막",
    "thanks for watching",
    "thank you for watching",
    "please subscribe",
)


def _safe_name(speaker: str) -> str:
    cleaned = re.sub(r"[^\w가-힣.-]+", "_", speaker, flags=re.UNICODE).strip("._")
    return cleaned or "speaker"


def get_embedder():
    global _embedder
    if _embedder is not None:
        return _embedder
    with _lock:
        if _embedder is None:
            import torch
            from pyannote.audio.pipelines.speaker_verification import (
                PretrainedSpeakerEmbedding,
            )

            print(f"[voice] loading speaker embedding: {config.SPEAKER_EMBEDDING_MODEL}")
            # GPU when available: about 1.3 s per utterance on CPU, a few tens of ms on the GPU
            # (measured 2026-12-02). The model is small (ResNet34), so it fits next to Whisper.
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            _embedder = PretrainedSpeakerEmbedding(
                config.SPEAKER_EMBEDDING_MODEL,
                device=device,
                token=config.HF_TOKEN or None,
            )
            print(f"[voice] speaker embedding ready on {device}")
    return _embedder


def get_whisper():
    global _whisper
    if _whisper is not None:
        return _whisper
    with _lock:
        if _whisper is None:
            import torch
            from transformers import (
                AutoModelForSpeechSeq2Seq,
                AutoProcessor,
                pipeline,
            )

            device = "cuda:0" if torch.cuda.is_available() else "cpu"
            dtype = torch.float16 if device.startswith("cuda") else torch.float32
            model_id = config.WHISPER_MODEL
            print(f"[voice] loading whisper: {model_id} on {device}")
            model = AutoModelForSpeechSeq2Seq.from_pretrained(
                model_id,
                dtype=dtype,
                low_cpu_mem_usage=True,
            )
            model.to(device)
            processor = AutoProcessor.from_pretrained(model_id)
            _whisper = pipeline(
                "automatic-speech-recognition",
                model=model,
                tokenizer=processor.tokenizer,
                feature_extractor=processor.feature_extractor,
                dtype=dtype,
                device=device,
            )
            print("[voice] whisper ready")
    return _whisper


def _as_float(wav: np.ndarray) -> np.ndarray:
    audio = np.asarray(wav, dtype=np.float32).reshape(-1)
    if audio.size == 0:
        raise ValueError(tr("녹음이 비어 있습니다.", "The recording is empty."))
    if float(np.max(np.abs(audio))) > 1.5:
        audio = audio / 32768.0
    return audio


def _peak_norm(audio: np.ndarray) -> np.ndarray:
    peak = float(np.max(np.abs(audio)))
    if peak <= 0:
        return audio
    return audio / peak * 0.9


def _rms(wav: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(wav)) + 1e-12))


def embed_wave(wav: np.ndarray) -> list[float]:
    """파형을 길이 1인 목소리 벡터로 바꿉니다. 너무 짧거나 거의 무음이면 등록을 거절합니다."""
    import torch

    audio = _as_float(wav)
    if audio.size < 16000 * 0.6:
        raise ValueError(
            tr("녹음이 너무 짧습니다. 안내 문장을 끝까지 읽어 주세요.", "The recording is too short. Read the whole sentence.")
        )
    if _rms(audio) < 0.008:
        raise ValueError(
            tr(
                "목소리가 거의 들리지 않습니다. 마이크를 가까이 하고 다시 읽어 주세요.",
                "The voice is barely audible. Move closer to the microphone and read again.",
            )
        )
    audio = _peak_norm(audio)
    tensor = torch.from_numpy(np.ascontiguousarray(audio)).view(1, 1, -1)
    embedder = get_embedder()
    with _infer_lock:
        vector = np.asarray(embedder(tensor)[0], dtype=np.float32)
    if not np.isfinite(vector).all():
        raise RuntimeError(tr("목소리 특징을 만들지 못했습니다. 다시 녹음해 주세요.", "Could not build a voice print. Please record again."))
    norm = float(np.linalg.norm(vector))
    if norm <= 0:
        raise RuntimeError(tr("목소리 특징이 비어 있습니다. 다시 녹음해 주세요.", "The voice print is empty. Please record again."))
    return (vector / norm).astype(np.float32).tolist()


def _cosine(left: list[float], right: list[float]) -> float:
    a = np.asarray(left, dtype=np.float32)
    b = np.asarray(right, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 0:
        return -1.0
    return float(np.dot(a, b) / denom)


def _best(vector: list[float], candidates: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, float]:
    best, best_score = None, -1.0
    for item in candidates:
        score = _cosine(vector, item["embedding"])
        if score > best_score:
            best, best_score = item, score
    return best, best_score


def _match_enrolled(meeting_id: int, vector: list[float]) -> tuple[str | None, float]:
    """등록된 목소리 중 가장 비슷한 이름. 임계값 미만이면 (None, 점수)."""
    best, score = _best(vector, db.list_voice_embeddings(meeting_id))
    if best is None or score < config.SPEAKER_MATCH_THRESHOLD:
        return None, score
    return str(best["speaker"]), score


def match_speaker(meeting_id: int, wav: np.ndarray) -> tuple[str, float]:
    """등록된 벡터 중 코사인 유사도가 가장 높은 이름을 고릅니다. 임계값 미만이면 미확인입니다."""
    unknown = tr("미확인", "Unknown")
    if not db.list_voice_embeddings(meeting_id):  # 등록된 목소리가 없는 회의(예: 강의)
        return unknown, -1.0
    name, score = _match_enrolled(meeting_id, embed_wave(wav))
    return (name or unknown), score


# 자동 화자: "비교 → 새 번호 추가/평균 갱신"을 한 번에 하나씩 해서 같은 번호가 두 번 생기지 않게 합니다.
_auto_lock = threading.Lock()


def assign_speaker(meeting_id: int, wav: np.ndarray, allow_new: bool) -> tuple[str, float]:
    """등록된 사람이면 실명, 아니면 자동 번호(Speaker 1, 2…)를 붙입니다.

    1. 등록 목소리와 SPEAKER_MATCH_THRESHOLD 이상 → 실명
    2. 자동 화자 평균 지문과 AUTO_SPEAKER_THRESHOLD 이상 → 그 번호(긴 발화면 평균 갱신)
    3. 안 맞고 AUTO_SPEAKER_MIN_SEC 이상 → 새 번호 (allow_new일 때만)
    4. 짧은 발화는 AUTO_SPEAKER_WEAK_THRESHOLD 이상인 가장 가까운 번호, 아니면 미확인
    allow_new=False(중간 자막)는 비교만 하고 표를 바꾸지 않습니다.
    """
    unknown = tr("미확인", "Unknown")
    if not config.AUTO_SPEAKERS:
        return match_speaker(meeting_id, wav)
    try:
        vector = embed_wave(wav)
    except ValueError:  # 너무 짧거나 거의 무음: 지문을 만들 수 없습니다
        return unknown, -1.0
    name, score = _match_enrolled(meeting_id, vector)
    if name:
        return name, score
    long_enough = _as_float(wav).size >= 16000 * config.AUTO_SPEAKER_MIN_SEC
    with _auto_lock:
        speakers = db.list_auto_speakers(meeting_id)
        best, best_score = _best(vector, speakers)
        if best is not None and best_score >= config.AUTO_SPEAKER_THRESHOLD:
            if allow_new and long_enough:
                count = int(best["count"])
                db.update_auto_speaker(
                    best["id"], db._merge_vectors(best["embedding"], count, vector, 1), count + 1
                )
            return str(best["label"]), best_score
        if not long_enough:
            if best is not None and best_score >= config.AUTO_SPEAKER_WEAK_THRESHOLD:
                return str(best["label"]), best_score
            return unknown, best_score
        if not allow_new:
            return unknown, best_score
        used = {db.auto_label_no(s["label"]) for s in speakers}
        n = max((x for x in used if x is not None), default=0) + 1
        label = db.auto_label(n)
        db.add_auto_speaker(meeting_id, label, vector)
        print(f"[voice] new auto speaker meeting={meeting_id} {label} (best={best_score:.3f})")
        return label, best_score


def _is_repetitive(text: str) -> bool:
    """Whisper loops the same phrase on noise. Drop those lines."""
    parts = [part for part in re.split(r"[\s.!?。,…~]+", text) if part]
    if parts:
        top = max(parts.count(part) for part in set(parts))
        if top >= 4 and top / len(parts) >= 0.6:
            return True
    compact = re.sub(r"[\s.!?。,…~]+", "", text)
    if len(compact) < 12:
        return False
    raw = compact.encode("utf-8")
    if len(raw) / max(len(zlib.compress(raw, 9)), 1) >= 2.4:
        return True
    for size in range(1, min(12, len(compact) // 4) + 1):
        counts: dict[str, int] = {}
        for start in range(0, len(compact) - size + 1, size):
            unit = compact[start : start + size]
            counts[unit] = counts.get(unit, 0) + 1
        best = max(counts.values(), default=0)
        if best >= 4 and best * size >= int(len(compact) * 0.65):
            return True
    return False


def _usable_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip(" .!?。")
    lowered = cleaned.lower()
    if len(cleaned) < 2:
        return ""
    for snippet in _HALLUCINATIONS:
        if snippet in lowered or snippet in cleaned:
            return ""
    if _is_repetitive(cleaned):
        return ""
    return cleaned


def _has_speech(wav: np.ndarray) -> bool:
    """Ignore a chunk that is mostly room noise."""
    audio = _as_float(wav)
    if audio.size < int(16000 * 0.5) or _rms(audio) < 0.01:
        return False
    frame = 480
    count = audio.size // frame
    if count < 8:
        return False
    frames = audio[: count * frame].reshape(count, frame)
    levels = np.sqrt(np.mean(np.square(frames), axis=1) + 1e-12)
    return float(np.mean(levels >= 0.015)) >= 0.12


def transcribe(wav: np.ndarray) -> str:
    audio = _peak_norm(_as_float(wav))
    pipe = get_whisper()
    with _infer_lock:
        generate_kwargs: dict[str, Any] = {
            "task": "transcribe",
            "condition_on_prev_tokens": False,
        }
        if config.WHISPER_LANGUAGE != "auto":
            generate_kwargs["language"] = config.WHISPER_LANGUAGE
        result = pipe(
            {"array": audio, "sampling_rate": 16000},
            generate_kwargs=generate_kwargs,
        )
    return _usable_text(str(result.get("text") or ""))


def registration_view(meeting_id: int) -> dict[str, Any] | None:
    view = db.voice_registration(meeting_id)
    if view is None:
        return None
    view["prompt"] = ENROLL_PROMPT
    return view


def enroll(meeting_id: int, speaker: str, wav: np.ndarray, add: bool = False) -> dict[str, Any]:
    """그 회의 참가자의 목소리를 등록합니다.

    add=True면 아직 참가자가 아닌 이름도 받아 참가자 목록에 더합니다. 이미 만든 회의에
    사람이 새로 들어와 이어서 녹음할 때 씁니다. 목소리 지문을 만든 뒤에만 더하므로,
    녹음이 짧거나 무음이라 실패하면 참가자 목록도 그대로입니다.
    """
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise ValueError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    name = " ".join(speaker.split())
    participants = list(meeting.get("participants") or [])
    if not name:
        raise ValueError(tr("참가자를 선택하세요.", "Choose a participant."))
    new_person = name not in participants
    if new_person and not add:
        raise ValueError(tr("이 회의 참가자 중에서 선택하세요.", "Choose one of this meeting's participants."))
    if new_person:
        if len(name) > 50:
            raise ValueError(tr("이름은 50자 이하로 적으세요.", "Keep names to 50 characters or fewer."))
        if db.auto_label_no(name) is not None or name in {"미확인", "Unknown"}:
            raise ValueError(
                tr(
                    f"'{name}'은 자동으로 붙는 화자 이름입니다. 실제 이름을 적으세요.",
                    f"'{name}' is a label the app gives automatically. Enter a real name.",
                )
            )
    embedding = embed_wave(wav)
    if new_person:
        db.update_meeting(meeting_id, participants=participants + [name])
    folder = Path(config.VOICE_DIR) / str(meeting_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_safe_name(name)}.wav"
    _write_wav(path, _peak_norm(_as_float(wav)))
    db.upsert_voice_profile(
        meeting_id,
        name,
        ENROLL_PROMPT,
        str(path),
        embedding,
    )
    view = registration_view(meeting_id)
    assert view is not None
    if view["ready"] and meeting.get("status") in {"draft", "enrolling"}:
        db.update_meeting(meeting_id, status="voices_ready")
    elif meeting.get("status") == "draft":
        db.update_meeting(meeting_id, status="enrolling")
    print(f"[voice] enrolled meeting={meeting_id} speaker={name}")
    return view


SPEAKER_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,49}$")


def profile_dir() -> Path:
    """저장 화자 녹음 폴더. 회의 폴더(숫자 이름)와 겹치지 않고, 회의 삭제와 무관합니다."""
    return Path(config.VOICE_DIR) / "profiles"


def normalize_speaker_key(speaker_key: str) -> str:
    key = speaker_key.strip().lower()
    if not SPEAKER_KEY_RE.match(key):
        raise ValueError(
            tr(
                "화자 ID는 영문 소문자·숫자로 시작하고 영문 소문자, 숫자, '.', '_', '-'만 쓸 수 있습니다 (2~50자). 예: lucas-kim",
                "A speaker ID is 2–50 characters: lowercase letters, digits, '.', '_' or '-', "
                "starting with a letter or digit. e.g. lucas-kim",
            )
        )
    return key


def enroll_profile(name: str, speaker_key: str, wav: np.ndarray, owner_id: int) -> dict[str, Any]:
    """회의 없이 화자를 저장합니다. 화자는 owner_id(등록한 사람) 것이고, 녹음은 그 사람 폴더에 둡니다
    (화자 ID는 사람마다 따로라, 같은 ID를 쓰는 다른 계정의 녹음을 덮어쓰지 않게).

    순서: 입력 검사 → 중복 ID 검사 → 임베딩 → 녹음 저장 → DB INSERT.
    임베딩이 실패하면 아무것도 저장하지 않고, INSERT가 실패하면 녹음 파일을 지웁니다.
    그래서 실패한 등록은 선택 가능한 화자로 남지 않습니다.
    """
    clean_name = re.sub(r"\s+", " ", name).strip()
    if not clean_name:
        raise ValueError(tr("이름을 입력하세요.", "Enter a name."))
    if len(clean_name) > 50:
        raise ValueError(tr("이름은 50자 이내로 입력하세요.", "Keep the name to 50 characters or fewer."))
    key = normalize_speaker_key(speaker_key)
    if db.speaker_key_exists(key, owner_id):
        raise db._duplicate_speaker(key)
    embedding = embed_wave(wav)
    folder = profile_dir() / str(owner_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_safe_name(key)}.wav"
    _write_wav(path, _peak_norm(_as_float(wav)))
    try:
        profile = db.add_speaker_profile(key, clean_name, ENROLL_PROMPT, str(path), embedding, owner_id)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print(f"[voice] saved speaker profile key={key} name={clean_name}")
    return profile


def delete_profile(profile_id: int, owner_id: int) -> bool:
    """남의 화자는 지우지 않고 False(없음과 같음)."""
    removed = db.delete_speaker_profile(profile_id, owner_id)
    if not removed:
        return False
    if removed.get("audio_path"):
        Path(removed["audio_path"]).unlink(missing_ok=True)
    return True


# ── Final captions before interim ones ──
# Interim captions (transcribe_partial) and final ones (transcribe_live) share the GPU through
# _infer_lock, one at a time. While a final caption is waiting, interim requests return at once
# with no text instead of queueing in front of it: a finished sentence matters more than a
# preview of the next one (measured: interim work held finals back 1.5–2.5 s, and the backlog grew
# when people spoke back to back).
_finals_lock = threading.Lock()
_finals_waiting = 0


def finals_waiting() -> bool:
    return _finals_waiting > 0


class final_caption:
    """`with final_caption():` marks a final caption as waiting or running (callers may enter it
    early, e.g. when an utterance is queued, so interim work stops before the worker even starts)."""

    def __enter__(self):
        global _finals_waiting
        with _finals_lock:
            _finals_waiting += 1
        return self

    def __exit__(self, *exc):
        global _finals_waiting
        with _finals_lock:
            _finals_waiting -= 1
        return False


# Interim speaker guess: a voice print for every interim caption cost as much as the caption
# itself. Per meeting, remember the guess and redo it only when the utterance has doubled in length
# (1 s, 2 s, 4 s, 8 s …). A shorter clip than last time means a new utterance started.
_partial_speaker: dict[int, tuple[int, str | None, float | None]] = {}


def transcribe_live(
    meeting_id: int, wav: np.ndarray, require_ready: bool = True, timestamp: str | None = None
) -> dict[str, Any]:
    with final_caption():
        return _transcribe_live(meeting_id, wav, require_ready, timestamp)


def _transcribe_live(
    meeting_id: int, wav: np.ndarray, require_ready: bool = True, timestamp: str | None = None
) -> dict[str, Any]:
    """require_ready=False: 장치 재생음 녹음(강의·통화). 등록되지 않은 화자는 미확인으로 남깁니다.
    timestamp: 회의록에 적을 발화 시각(없으면 지금)."""
    view = registration_view(meeting_id)
    if view is None:
        raise ValueError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    if require_ready and not view["ready"]:
        raise NotReadyError(
            tr(
                "모든 참가자 목소리를 등록한 뒤 실시간 회의를 시작하세요.",
                "Enroll every participant's voice before starting the live meeting.",
            )
        )
    if not _has_speech(wav):
        return {
            "skipped": True,
            "reason": tr("말소리가 거의 없어서 건너뛰었습니다.", "Skipped: almost no speech."),
            "transcript": db.get_meeting(meeting_id).get("transcript") or [],  # type: ignore[union-attr]
        }
    speaker, score = assign_speaker(meeting_id, wav, allow_new=True)
    text = transcribe(wav)
    if not text:
        return {
            "skipped": True,
            "reason": tr("이번 구간에서는 문장을 인식하지 못했습니다.", "No sentence was recognized in this part."),
            "speaker": speaker,
            "score": round(score, 3),
            "transcript": db.get_meeting(meeting_id).get("transcript") or [],  # type: ignore[union-attr]
        }
    updated = db.append_utterance(meeting_id, speaker, text, timestamp=timestamp)
    # Keep this utterance's audio so the meeting-end pass (final_asr.py) can re-transcribe it
    # with Qwen3-ASR while keeping the speaker and timestamp from now.
    last = ((updated or {}).get("transcript") or [None])[-1]
    if last and last.get("text") == text.strip():
        try:
            from backend.app import final_asr

            final_asr.save_live_clip(meeting_id, int(last["seq"]), _as_float(wav))
        except Exception as exc:  # noqa: BLE001
            print(f"[voice] could not save live clip: {exc}")
    print(
        f"[voice] live meeting={meeting_id} speaker={speaker} "
        f"score={score:.3f} text={text[:40]}"
    )
    return {
        "skipped": False,
        "speaker": speaker,
        "text": text,
        "score": round(score, 3),
        "transcript": (updated or {}).get("transcript") or [],
    }


def transcribe_partial(meeting_id: int, wav: np.ndarray, require_ready: bool = True) -> dict[str, Any]:
    """말하는 도중의 중간 인식. 회의록에 저장하지 않고 화면 표시용으로만 돌려줍니다.

    브라우저가 아직 끝나지 않은 발화를 1초 남짓마다 보내면, 지금까지의 글자와
    추정 화자를 돌려줍니다. 발화가 끝나면 transcribe_live()가 확정본을 저장합니다.
    """
    view = registration_view(meeting_id)
    if view is None:
        raise ValueError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    if require_ready and not view["ready"]:
        raise NotReadyError(
            tr(
                "모든 참가자 목소리를 등록한 뒤 실시간 회의를 시작하세요.",
                "Enroll every participant's voice before starting the live meeting.",
            )
        )
    busy = {"text": "", "speaker": None, "score": None, "busy": True}
    if finals_waiting():
        return busy  # a finished sentence is waiting for the GPU; it goes first
    if not _has_speech(wav):
        return {"text": "", "speaker": None, "score": None}
    size = _as_float(wav).size
    done_at, speaker, score = _partial_speaker.get(meeting_id, (0, None, None))
    if size < done_at:  # a new utterance: forget the last guess
        done_at, speaker, score = 0, None, None
    if size >= 16000 and size >= 2 * done_at:  # 1초 이상일 때만, 길이가 두 배가 될 때마다 다시 추정
        try:
            speaker, best = assign_speaker(meeting_id, wav, allow_new=False)
            score = round(best, 3)
        except ValueError:
            speaker = None
        _partial_speaker[meeting_id] = (size, speaker, score)
    if finals_waiting():
        return busy
    return {"text": transcribe(wav), "speaker": speaker, "score": score}


def _write_wav(path: Path, wav: np.ndarray) -> None:
    import soundfile as sf

    sf.write(str(path), wav, 16000, subtype="PCM_16")
