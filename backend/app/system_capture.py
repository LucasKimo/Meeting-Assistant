"""장치 재생음 녹음: 같은 Windows PC의 스피커·헤드셋 소리를 WASAPI loopback으로 받습니다.

Firefox에서 재생한 강의나 Zoom·Teams 소리를 브라우저 탭 공유 없이 받기 위한 경로입니다.
웹 화면은 시작·종료만 제어하고, 캡처는 이 백엔드 프로세스 안의 스레드가 합니다.
기본은 loopback 스트림 하나만 엽니다. 마이크를 함께 고르면(온라인 회의에서 내 목소리도 남기기)
이 PC의 마이크도 열어 두 소리를 섞은 한 스트림으로 녹음합니다(아래 "마이크 함께 녹음").

흐름 (한 녹음 = CaptureSession 하나, PC 전체에서 동시에 하나)
----------------------------------------------------------------
  리더 스레드   loopback 스트림을 20 ms마다 읽음 → mono → 16 kHz
                ├─ device.wav 에 곧바로 기록 (전사 결과를 기다리지 않음, 1 s마다 flush)
                └─ 발화 분할기(브라우저 segmenter.ts와 같은 규칙)
                     ├─ 닫힌 발화 → segments/NNNN.wav 저장 + manifest.json 기록 → 전사 큐
                     └─ 말하는 중 1.2 s마다 → 중간 인식 요청(임시 자막)
  전사 워커     큐를 순서대로 voice_engine.transcribe_live (Whisper + 등록 화자 매칭)
  중간 인식     voice_engine.transcribe_partial (저장 안 함, 실패해도 무시)

전사가 느리거나 실패해도 리더는 막히지 않습니다. 오디오는 이미 디스크에 있고,
회의 종료 때 final_asr.refine_capture()가 저장된 조각 전체를 Qwen3로 다시 받아 적습니다.
그래서 Whisper가 실패해 회의록 번호(seq)가 없는 구간도 최종 회의록에 들어갑니다.

마이크 함께 녹음
----------------
마이크는 조용해도 쉬지 않고 샘플을 보내지만, loopback은 재생이 멈추면 아무것도 안 보낼 수 있습니다.
그래서 마이크가 있으면 마이크를 기준 시간축으로 삼고, loopback은 그 위에 더합니다(모자라면 무음).
loopback이 아직 섞지 않은 마이크 분량보다 0.3 s 넘게 앞서면(두 장치의 시계 차이) 오래된 쪽을 버려 맞춥니다.
리더가 잠깐 밀려 두 스트림이 몇 초씩 한꺼번에 들어오는 것은 시계 차이가 아니므로 버리지 않습니다.
섞인 소리 하나를 기존과 똑같이 분할·전사하므로, 내 목소리도 자동 화자 번호와 종료 후 재분리에 들어갑니다.
스피커로 들으면 마이크가 상대 목소리를 다시 담아 메아리가 생기므로 헤드셋을 권합니다.

무음과 끊김
-----------
재생이 멈추면(영상 일시정지) 장치는 무음을 보내거나 아무것도 보내지 않습니다.
받은 샘플이 지난 시간보다 모자라면 그만큼 무음을 채워 녹음을 이어가고 상태만 'silent'로 둡니다.
스트림 읽기 오류나 스트림 중단(장치 제거·무효화)일 때만 'disconnected'로 바꾸고,
그때까지의 파일을 닫아 보존합니다.
"""

from __future__ import annotations

import json
import math
import os
import queue
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from shared import config, db
from shared.i18n import get_lang, set_lang, tr

# PortAudio의 초기화·종료(Pa_Initialize/Pa_Terminate)와 스트림 열기·닫기는 스레드 안전하지 않습니다.
# 동시에 부르면 네이티브 assertion(pa_front.c)으로 백엔드 프로세스 전체가 죽으므로 한 번에 하나만 합니다.
_PA_LOCK = threading.RLock()

KST = timezone(timedelta(hours=9))
RATE = 16000
BLOCK = RATE // 10  # 100 ms, the segmenter's window

# Same endpointing as web/src/audio/segmenter.ts
SPEECH_RMS = 0.008
MIN_SPEECH_SEC = 0.7
SILENCE_SEC = 0.7
MAX_SPEECH_SEC = 12.0
PARTIAL_EVERY_SEC = 1.2
PARTIAL_MIN_SPEECH_SEC = 0.8

SILENT_AFTER_SEC = 1.5  # this long below SPEECH_RMS -> state "silent"
GAP_FILL_SEC = 0.5  # no data for this long -> pad with silence so the timeline keeps going
STALL_SEC = 3.0  # no data for this long -> check that the stream is still alive
HEARTBEAT_SEC = 30.0  # no status poll for this long -> stop (tab closed)
DRAIN_TIMEOUT_SEC = 120.0
FAKE_INDEX = 9999
FAKE_MIC_INDEX = 9998
SECONDARY_MAX_SEC = 0.3  # the mixed-in stream may run this far ahead before old audio is dropped


class CaptureError(RuntimeError):
    pass


class BusyError(CaptureError):
    pass


def _now_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


# ── 장치 ──────────────────────────────────────────────────────


def _fake() -> dict[str, Any] | None:
    """CAPTURE_FAKE_DEVICE=<wav>[;disconnect=<sec>] (테스트 전용)."""
    raw = config.CAPTURE_FAKE_DEVICE
    if not raw:
        return None
    path, *opts = raw.split(";")
    out: dict[str, Any] = {"path": path.strip(), "disconnect": None}
    for opt in opts:
        key, _, value = opt.partition("=")
        if key.strip() == "disconnect" and value.strip():
            out["disconnect"] = float(value)
    return out


def availability() -> dict[str, Any]:
    """{available, reason, devices, inputs}. 사용할 수 없으면 그 이유를 돌려줍니다.

    devices: 녹음할 출력 장치(loopback), inputs: 함께 녹음할 수 있는 마이크.
    """
    fake = _fake()
    if fake:
        mic = config.CAPTURE_FAKE_MIC
        return {
            "available": True,
            "reason": None,
            "devices": [{"index": FAKE_INDEX, "name": f"Test device ({Path(fake['path']).name})", "default": True}],
            "inputs": [{"index": FAKE_MIC_INDEX, "name": f"Test microphone ({Path(mic).name})", "default": True}]
            if mic
            else [],
        }
    if sys.platform != "win32":
        return {"available": False, "reason": tr(
            "장치 재생음 녹음은 Windows에서 실행 중인 백엔드에서만 쓸 수 있습니다.",
            "Device audio recording works only when the backend runs on Windows.",
        ), "devices": []}
    if not config.SYSTEM_AUDIO_CAPTURE:
        return {"available": False, "reason": tr(
            "백엔드 설정에서 꺼져 있습니다 (SYSTEM_AUDIO_CAPTURE=false).",
            "Turned off in the backend settings (SYSTEM_AUDIO_CAPTURE=false).",
        ), "devices": []}
    try:
        import pyaudiowpatch  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": tr(
            f"PyAudioWPatch가 설치되어 있지 않습니다: pip install PyAudioWPatch ({exc})",
            f"PyAudioWPatch is not installed: pip install PyAudioWPatch ({exc})",
        ), "devices": []}
    try:
        devices = list_output_devices()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": tr(
            f"WASAPI 장치를 읽지 못했습니다: {exc}", f"Could not read the WASAPI devices: {exc}"
        ), "devices": []}
    if not devices:
        return {"available": False, "reason": tr(
            "녹음할 수 있는 출력 장치(스피커·헤드셋)가 없습니다.",
            "No output device (speaker or headset) to record from.",
        ), "devices": []}
    try:
        inputs = list_input_devices()
    except Exception as exc:  # noqa: BLE001  device audio still works without a microphone
        print(f"[capture] could not list microphones: {exc}")
        inputs = []
    return {"available": True, "reason": None, "devices": devices, "inputs": inputs}


def list_output_devices() -> list[dict[str, Any]]:
    """출력 장치의 loopback 짝."""
    import pyaudiowpatch as pa

    with _PA_LOCK:
        return _list_output_devices(pa)


def _list_output_devices(pa) -> list[dict[str, Any]]:
    p = pa.PyAudio()
    try:
        wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
        default_name = ""
        if wasapi.get("defaultOutputDevice", -1) >= 0:
            default_name = p.get_device_info_by_index(wasapi["defaultOutputDevice"])["name"]
        out = []
        for dev in p.get_loopback_device_info_generator():
            name = str(dev["name"]).replace(" [Loopback]", "")
            out.append({"index": int(dev["index"]), "name": name, "default": name == default_name})
        out.sort(key=lambda d: (not d["default"], d["name"]))
        return out
    finally:
        p.terminate()


def list_input_devices() -> list[dict[str, Any]]:
    """WASAPI 마이크(입력 장치). 사용자가 '마이크도 함께'를 고를 때만 엽니다."""
    import pyaudiowpatch as pa

    with _PA_LOCK:
        p = pa.PyAudio()
        try:
            wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
            default_index = wasapi.get("defaultInputDevice", -1)
            out = []
            for i in range(wasapi["deviceCount"]):
                dev = p.get_device_info_by_host_api_device_index(wasapi["index"], i)
                if dev.get("isLoopbackDevice") or int(dev.get("maxInputChannels", 0)) < 1:
                    continue
                out.append({"index": int(dev["index"]), "name": str(dev["name"]), "default": int(dev["index"]) == default_index})
            out.sort(key=lambda d: (not d["default"], d["name"]))
            return out
        finally:
            p.terminate()


class _Source:
    """열린 스트림 하나(loopback 또는 마이크)와 그 리샘플러."""

    def __init__(self, stream, rate: int, channels: int, name: str, pa_handle) -> None:
        self.stream, self.rate, self.channels, self.name, self.pa = stream, rate, channels, name, pa_handle
        self.resampler = StreamResampler(rate)

    def read(self) -> np.ndarray | None:
        """지금 읽을 수 있는 만큼 읽어 mono로. 없으면 None."""
        n = self.stream.get_read_available()
        if n <= 0:
            return None
        raw = np.frombuffer(self.stream.read(n, exception_on_overflow=False), np.float32)
        return raw.reshape(-1, self.channels).mean(axis=1)

    def close(self) -> None:
        try:
            self.stream.close()
        except Exception:  # noqa: BLE001
            pass
        if self.pa is not None:
            try:
                self.pa.terminate()
            except Exception:  # noqa: BLE001
                pass
            self.pa = None


class _FakeStream:
    """WAV 파일을 실시간 속도로 흘리는 가짜 loopback 스트림 (테스트 전용). 파일이 끝나면 무음."""

    def __init__(self, path: str, disconnect: float | None) -> None:
        import soundfile as sf

        data, rate = sf.read(path, dtype="float32", always_2d=True)
        self.rate = int(rate)
        self.channels = data.shape[1]
        self.data = data
        self.pos = 0
        # The clock starts at the first read, so a fake call and a fake microphone opened a moment
        # apart still start together (a real device would have been capturing in between).
        self.t0: float | None = None
        self.disconnect = disconnect

    def get_read_available(self) -> int:
        if self.t0 is None:
            self.t0 = time.monotonic()
        elapsed = time.monotonic() - self.t0
        if self.disconnect is not None and elapsed >= self.disconnect:
            raise OSError("[Errno -9999] Unanticipated host error (test: device removed)")
        return max(0, int(elapsed * self.rate) - self.pos)

    def read(self, n: int, exception_on_overflow: bool = False) -> bytes:
        chunk = self.data[self.pos : self.pos + n]
        if len(chunk) < n:
            chunk = np.concatenate([chunk, np.zeros((n - len(chunk), self.channels), np.float32)])
        self.pos += n
        return chunk.astype(np.float32).tobytes()

    def is_active(self) -> bool:
        return True

    def close(self) -> None:
        pass


# ── 신호 처리 ─────────────────────────────────────────────────


class StreamResampler:
    """장치 샘플레이트 → 16 kHz. 블록 경계에서 끊기지 않게 필터 상태와 위상을 이어 갑니다."""

    def __init__(self, rate: int) -> None:
        from scipy.signal import firwin

        self.rate = rate
        self.step = rate / RATE
        self.passthrough = rate == RATE
        if not self.passthrough:
            self.taps = firwin(63, 7600 / (rate / 2))
            self.zi = np.zeros(len(self.taps) - 1)
        self.prev = 0.0
        self.pos = 0.0  # next output position, in input samples relative to `prev`

    def push(self, x: np.ndarray) -> np.ndarray:
        if self.passthrough or x.size == 0:
            return x.astype(np.float32)
        from scipy.signal import lfilter

        filtered, self.zi = lfilter(self.taps, 1.0, x.astype(np.float64), zi=self.zi)
        buf = np.concatenate([[self.prev], filtered])
        last = len(buf) - 1
        if self.pos > last:
            self.pos -= last
            self.prev = buf[-1]
            return np.zeros(0, np.float32)
        t = np.arange(self.pos, last, self.step)
        out = np.interp(t, np.arange(len(buf)), buf)
        self.pos = (t[-1] + self.step - last) if t.size else self.pos - last
        self.prev = buf[-1]
        return out.astype(np.float32)


class Segmenter:
    """web/src/audio/segmenter.ts 와 같은 RMS 끝점 검출. 발화 시작 위치(샘플)도 기억합니다."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.chunks: list[np.ndarray] = []
        self.speech_sec = 0.0
        self.silence_sec = 0.0
        self.heard = False
        self.start = 0

    def push(self, block: np.ndarray, pos: int) -> tuple[int, np.ndarray] | None:
        rms = float(np.sqrt(np.mean(np.square(block)) + 1e-12))
        dur = block.size / RATE
        if rms >= SPEECH_RMS:
            if not self.heard:
                self.chunks = []
                self.start = pos
            self.chunks.append(block)
            self.heard = True
            self.speech_sec += dur
            self.silence_sec = 0.0
        elif self.heard:
            self.chunks.append(block)
            self.silence_sec += dur
        if not (self.heard and (self.silence_sec >= SILENCE_SEC or self.speech_sec >= MAX_SPEECH_SEC)):
            return None
        out = (self.start, np.concatenate(self.chunks))
        keep = self.speech_sec >= MIN_SPEECH_SEC
        self.reset()
        return out if keep else None

    def snapshot(self) -> np.ndarray | None:
        return np.concatenate(self.chunks) if self.heard and self.chunks else None

    def flush(self) -> tuple[int, np.ndarray] | None:
        out = (self.start, np.concatenate(self.chunks)) if self.heard and self.chunks else None
        keep = self.heard and self.speech_sec >= MIN_SPEECH_SEC
        self.reset()
        return out if keep else None


def _dbfs(x: float) -> float:
    return round(20 * math.log10(max(x, 1e-6)), 1)


# ── 저장 위치와 manifest ─────────────────────────────────────


def meeting_dir(meeting_id: int) -> Path:
    return Path(config.CAPTURE_DIR) / str(meeting_id)


def list_manifests(meeting_id: int) -> list[dict[str, Any]]:
    """그 회의의 녹음(들)의 manifest, 시작 순서대로."""
    out = []
    folder = meeting_dir(meeting_id)
    if not folder.is_dir():
        return out
    for path in folder.glob("*/manifest.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            data["_dir"] = str(path.parent)
            out.append(data)
        except Exception as exc:  # noqa: BLE001
            print(f"[capture] unreadable manifest {path}: {exc}")
    out.sort(key=lambda m: m.get("started_epoch", 0))
    return out


def write_manifest(folder: Path, data: dict[str, Any]) -> None:
    """임시 파일에 쓰고 바꿔치기해서, 도중에 꺼져도 깨진 manifest가 남지 않게 합니다."""
    clean = {k: v for k, v in data.items() if not k.startswith("_")}
    tmp = folder / "manifest.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, folder / "manifest.json")


# ── 녹음 세션 ─────────────────────────────────────────────────


def voice_engine_final_caption():
    from backend.app import voice_engine

    return voice_engine.final_caption()


class CaptureSession:
    def __init__(self, meeting_id: int, device_index: int, mic_index: int | None = None) -> None:
        self.meeting_id = meeting_id
        self.device_index = device_index
        self.mic_index = mic_index
        self.mic: _Source | None = None
        self.loop: _Source | None = None
        self.id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        self.folder = meeting_dir(meeting_id) / self.id
        self.seg_dir = self.folder / "segments"
        self.lock = threading.RLock()
        self.stop_lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.state = "starting"  # recording | silent | disconnected | save_failed | stopping | stopped
        self.error: str | None = None
        self.disconnected_at: float | None = None
        self.samples = 0  # 16 kHz samples written to device.wav
        self.level_rms = 0.0
        self.level_peak = 0.0
        self.quiet_sec = 0.0
        self.last_poll = time.monotonic()
        self.interim: dict[str, Any] | None = None
        self.partial_req: tuple[int, np.ndarray] | None = None
        self.partial_evt = threading.Event()
        self.utt_no = 0  # id of the utterance being spoken; bumps when one closes
        self.queue: queue.Queue = queue.Queue()
        self.pending = 0
        self.started_mono = 0.0
        self.started_wall = datetime.now(KST)
        self.result: dict[str, Any] | None = None
        self.manifest: dict[str, Any] = {}
        self.threads: list[threading.Thread] = []
        self.device_name = ""

    # ---- lifecycle ----

    def start(self) -> None:
        self.seg_dir.mkdir(parents=True, exist_ok=True)
        stream, rate, channels, self.device_name, pa_handle = self._open_stream()
        self.loop = _Source(stream, rate, channels, self.device_name, pa_handle)
        if self.mic_index is not None:
            try:
                self.mic = self._open_mic()
            except Exception:
                with _PA_LOCK:
                    self.loop.close()
                raise
        import soundfile as sf

        self.wav = sf.SoundFile(str(self.folder / "device.wav"), "w", samplerate=RATE, channels=1, subtype="PCM_16")
        self.segmenter = Segmenter()
        self.manifest = {
            "capture_id": self.id,
            "meeting_id": self.meeting_id,
            "source": "device",
            "device": {"index": self.device_index, "name": self.device_name, "rate": rate, "channels": channels},
            "mic": {"index": self.mic_index, "name": self.mic.name, "rate": self.mic.rate, "channels": self.mic.channels}
            if self.mic
            else None,
            "started_at": self.started_wall.strftime("%Y-%m-%d %H:%M:%S"),
            "started_epoch": time.time(),
            "sample_rate": RATE,
            "audio": "device.wav",
            "state": "recording",
            "seconds": 0.0,
            "segments": [],
            "finish": None,
        }
        write_manifest(self.folder, self.manifest)
        self.started_mono = time.monotonic()
        self.state = "recording"
        mic_note = f"microphone {self.mic.name} ({self.mic.rate} Hz)" if self.mic else "no microphone"
        print(f"[capture] meeting={self.meeting_id} opened loopback: {self.device_name} ({rate} Hz, {channels} ch); {mic_note}")
        lang = get_lang()  # the threads keep the language of the request that started the recording

        def run(fn):
            def _run():
                set_lang(lang)
                fn()
            return _run

        for target, name in ((self._reader, "reader"), (self._worker, "live"), (self._partials, "partial"), (self._watchdog, "watchdog")):
            t = threading.Thread(target=run(target), name=f"capture-{name}", daemon=True)
            t.start()
            self.threads.append(t)

    def _open_stream(self):
        fake = _fake()
        if fake:
            s = _FakeStream(fake["path"], fake["disconnect"])
            return s, s.rate, s.channels, f"Test device ({Path(fake['path']).name})", None
        import pyaudiowpatch as pa

        with _PA_LOCK:
            return self._open_loopback(pa)

    def _open_loopback(self, pa):
        p = pa.PyAudio()
        try:
            dev = p.get_device_info_by_index(self.device_index)
            if not dev.get("isLoopbackDevice"):
                raise CaptureError(tr("선택한 장치는 출력 장치의 loopback이 아닙니다.", "The chosen device is not an output (loopback) device."))
            rate = int(dev["defaultSampleRate"])
            channels = max(1, int(dev["maxInputChannels"]))
            stream = p.open(
                format=pa.paFloat32, channels=channels, rate=rate, input=True,
                input_device_index=self.device_index, frames_per_buffer=int(rate * 0.02),
            )
        except Exception:
            p.terminate()
            raise
        return stream, rate, channels, str(dev["name"]).replace(" [Loopback]", ""), p

    def _open_mic(self) -> _Source:
        if self.mic_index == FAKE_MIC_INDEX and config.CAPTURE_FAKE_MIC:
            s = _FakeStream(config.CAPTURE_FAKE_MIC, None)
            return _Source(s, s.rate, s.channels, f"Test microphone ({Path(config.CAPTURE_FAKE_MIC).name})", None)
        import pyaudiowpatch as pa

        with _PA_LOCK:
            p = pa.PyAudio()
            try:
                dev = p.get_device_info_by_index(self.mic_index)
                if dev.get("isLoopbackDevice") or int(dev.get("maxInputChannels", 0)) < 1:
                    raise CaptureError(tr("선택한 장치는 마이크가 아닙니다.", "The chosen device is not a microphone."))
                rate = int(dev["defaultSampleRate"])
                channels = max(1, min(2, int(dev["maxInputChannels"])))
                stream = p.open(
                    format=pa.paFloat32, channels=channels, rate=rate, input=True,
                    input_device_index=self.mic_index, frames_per_buffer=int(rate * 0.02),
                )
            except Exception:
                p.terminate()
                raise
            return _Source(stream, rate, channels, str(dev["name"]), p)

    def _close_stream(self) -> None:
        with _PA_LOCK:
            for src in (self.loop, self.mic):
                if src is not None:
                    src.close()

    # ---- reader: device -> device.wav + segmenter ----

    def _reader(self) -> None:
        # The timeline follows the "primary" stream: the microphone when there is one (it never
        # stops sending), else the loopback. The other stream is mixed in on top of it.
        primary, secondary = (self.mic, self.loop) if self.mic else (self.loop, None)
        rate = primary.rate
        delivered = 0  # primary frames received (+ padded)
        last_data = time.monotonic()
        last_flush = time.monotonic()
        carry = np.zeros(0, np.float32)
        extra = np.zeros(0, np.float32)  # secondary audio waiting to be mixed in (16 kHz)
        try:
            while not self.stop_evt.is_set():
                now = time.monotonic()
                try:
                    frames = primary.read()
                    if frames is not None:
                        last_data = now
                    elif now - last_data >= STALL_SEC and not primary.stream.is_active():
                        raise OSError("the audio stream stopped")
                    if secondary is not None:
                        more = secondary.read()
                        if more is not None:
                            extra = np.concatenate([extra, secondary.resampler.push(more)])
                except Exception as exc:  # noqa: BLE001  device removed / invalidated
                    self._disconnected(exc)
                    break
                if frames is None:
                    # Nothing came: a paused video on a device that sends no data. Keep the timeline
                    # going with silence instead of treating it as a failure.
                    behind = (now - self.started_mono) * rate - delivered
                    if now - last_data >= GAP_FILL_SEC and behind > rate * 0.2:
                        frames = np.zeros(int(behind - rate * 0.1), np.float32)
                if frames is not None and frames.size:
                    delivered += frames.size
                    carry = np.concatenate([carry, primary.resampler.push(frames)])
                    while carry.size >= BLOCK:
                        block, carry = carry[:BLOCK], carry[BLOCK:]
                        if secondary is not None:
                            block, extra = self._mix(block, extra)
                        self._block(block)
                if secondary is not None:
                    # `carry` is primary audio not mixed yet; secondary audio beyond that is ahead
                    # of the timeline (clock drift, or the secondary started first). Drop the oldest
                    # part so both line up. A late read of both streams is not drift: it arrives
                    # together, so it is matched by `carry` and kept.
                    ahead = extra.size - carry.size
                    if ahead > int(RATE * SECONDARY_MAX_SEC):
                        extra = extra[ahead:]
                if now - last_flush >= 1.0:
                    self.wav.flush()
                    last_flush = now
                time.sleep(0.02)
            if carry.size:
                if secondary is not None:
                    carry, extra = self._mix(carry, extra)
                self._block(carry)
        except Exception as exc:  # noqa: BLE001  writing failed
            self._save_failed(exc)

    @staticmethod
    def _mix(block: np.ndarray, extra: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """block에 같은 길이만큼 다른 스트림 소리를 더합니다. 모자라면 그만큼 무음입니다."""
        part, extra = extra[: block.size], extra[block.size :]
        mixed = block.copy()
        mixed[: part.size] += part
        return np.clip(mixed, -1.0, 1.0), extra

    def _block(self, block: np.ndarray) -> None:
        pos = self.samples
        self.wav.write(block)  # raises on disk errors -> save_failed
        self.samples += block.size
        rms = float(np.sqrt(np.mean(np.square(block)) + 1e-12))
        self.level_rms, self.level_peak = rms, float(np.max(np.abs(block))) if block.size else 0.0
        self.quiet_sec = self.quiet_sec + block.size / RATE if rms < SPEECH_RMS else 0.0
        with self.lock:
            if self.state in ("recording", "silent"):
                self.state = "silent" if self.quiet_sec >= SILENT_AFTER_SEC else "recording"
        done = self.segmenter.push(block, pos)
        if done is not None:
            self._close_utterance(*done)
            return
        if not self.segmenter.heard:
            if self.interim is not None:
                self.utt_no += 1
                self.interim = None
            return
        due = self.segmenter.speech_sec >= PARTIAL_MIN_SPEECH_SEC and (
            time.monotonic() - getattr(self, "_last_partial", 0.0) >= PARTIAL_EVERY_SEC
        )
        if due and self.partial_req is None:
            snap = self.segmenter.snapshot()
            if snap is not None:
                self._last_partial = time.monotonic()
                self.partial_req = (self.utt_no, snap)
                self.partial_evt.set()

    def _close_utterance(self, start: int, audio: np.ndarray) -> None:
        """조각을 먼저 디스크와 manifest에 남기고, 그다음 전사 큐에 넣습니다."""
        import soundfile as sf

        with self.lock:
            idx = len(self.manifest["segments"]) + 1
            name = f"segments/{idx:04d}.wav"
            sf.write(str(self.folder / name), audio, RATE, subtype="PCM_16")
            seg = {
                "idx": idx,
                "file": name,
                "start_sec": round(start / RATE, 2),
                "end_sec": round((start + audio.size) / RATE, 2),
                "live": {"status": "pending"},
            }
            self.manifest["segments"].append(seg)
            self.manifest["seconds"] = round(self.samples / RATE, 2)
            write_manifest(self.folder, self.manifest)
            self.pending += 1
            interim = self.interim
            self.utt_no += 1
            self.interim = None
        # Count it as a waiting final caption right away, so interim work stops before the
        # worker picks it up (voice_engine.final_caption).
        mark = voice_engine_final_caption()
        mark.__enter__()
        self.queue.put((seg, audio, interim, mark))

    # ---- live transcription (Whisper + speaker match) ----

    def _worker(self) -> None:
        from backend.app import voice_engine

        while True:
            item = self.queue.get()
            if item is None:
                return
            seg, audio, _interim, mark = item
            when = (self.started_wall + timedelta(seconds=seg["start_sec"])).strftime("%Y-%m-%d %H:%M:%S")
            try:
                if seg["idx"] in config.CAPTURE_TEST_FAIL_LIVE:
                    raise RuntimeError("test: live transcription forced to fail")
                res = voice_engine.transcribe_live(self.meeting_id, audio, require_ready=False, timestamp=when)
                if res.get("skipped"):
                    live = {"status": "skipped", "reason": res.get("reason")}
                else:
                    last = (res.get("transcript") or [{}])[-1]
                    live = {
                        "status": "ok",
                        "seq": last.get("seq"),
                        "speaker": res.get("speaker"),
                        "score": res.get("score"),
                        "text": res.get("text"),
                    }
            except Exception as exc:  # noqa: BLE001  the audio is already saved; final ASR will retry
                print(f"[capture] live transcription failed for segment {seg['idx']}: {exc}")
                live = {"status": "failed", "error": str(exc)[:200]}
            mark.__exit__(None, None, None)
            with self.lock:
                seg["live"] = live
                self.pending -= 1
                try:
                    write_manifest(self.folder, self.manifest)
                except Exception as exc:  # noqa: BLE001
                    self._save_failed(exc)

    def _partials(self) -> None:
        from backend.app import voice_engine

        while not self.stop_evt.is_set():
            if not self.partial_evt.wait(0.2):
                continue
            self.partial_evt.clear()
            req, self.partial_req = self.partial_req, None
            if req is None:
                continue
            utt, audio = req
            if self.pending > 0:
                continue  # finished sentences are waiting; they go first
            try:
                res = voice_engine.transcribe_partial(self.meeting_id, audio, require_ready=False)
                if utt == self.utt_no and res.get("text"):
                    self.interim = {"speaker": res.get("speaker"), "text": res["text"]}
            except Exception:  # noqa: BLE001  interim text is best-effort
                pass

    def _watchdog(self) -> None:
        while not self.stop_evt.wait(1.0):
            if time.monotonic() - self.last_poll > HEARTBEAT_SEC:
                print(f"[capture] no status poll for {HEARTBEAT_SEC:.0f}s; stopping meeting={self.meeting_id}")
                threading.Thread(target=self.stop, daemon=True).start()
                return

    # ---- failures ----

    def _disconnected(self, exc: Exception) -> None:
        print(f"[capture] device disconnected: {exc}")
        with self.lock:
            self.state = "disconnected"
            self.error = str(exc)[:200]
            self.disconnected_at = self.samples / RATE

    def _save_failed(self, exc: Exception) -> None:
        print(f"[capture] saving failed: {exc}")
        with self.lock:
            self.state = "save_failed"
            self.error = str(exc)[:200]
        self.stop_evt.set()

    # ---- stop ----

    def stop(self) -> dict[str, Any]:
        """마지막 오디오까지 저장하고 파일을 닫은 뒤 결과를 돌려줍니다. 여러 번 불러도 같은 결과."""
        with self.stop_lock:  # a second caller waits for the first and gets the same result
            if self.result is not None:
                return self.result
            return self._stop()

    def _stop(self) -> dict[str, Any]:
        with self.lock:
            ended_state = self.state
            if self.state in ("recording", "silent"):
                self.state = "stopping"
        self.stop_evt.set()
        self.partial_evt.set()
        reader = self.threads[0] if self.threads else None
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=10)
        self._close_stream()
        save_error = self.error if self.state == "save_failed" else None
        try:
            last = self.segmenter.flush()  # the words right before Stop
            if last is not None and save_error is None:
                self._close_utterance(*last)
        except Exception as exc:  # noqa: BLE001
            save_error = str(exc)[:200]
        self.queue.put(None)
        worker = self.threads[1] if len(self.threads) > 1 else None
        if worker is not None:
            worker.join(timeout=DRAIN_TIMEOUT_SEC)
        try:
            self.wav.close()
        except Exception as exc:  # noqa: BLE001
            save_error = save_error or str(exc)[:200]
        with self.lock:
            segs = self.manifest.get("segments", [])
            counts = {s: sum(1 for x in segs if x["live"]["status"] == s) for s in ("ok", "failed", "skipped", "pending")}
            was_cut = self.state == "disconnected" or ended_state == "disconnected"
            final_state = "save_failed" if save_error else ("disconnected" if was_cut else "stopped")
            self.manifest.update(
                state=final_state,
                seconds=round(self.samples / RATE, 2),
                stopped_at=_now_kst(),
                error=save_error or self.error,
                disconnected_at=self.disconnected_at,
            )
            try:
                write_manifest(self.folder, self.manifest)
            except Exception as exc:  # noqa: BLE001
                save_error = save_error or str(exc)[:200]
                final_state = "save_failed"
            self.state = final_state
            self.result = {
                "capture_id": self.id,
                "saved": save_error is None,
                "state": final_state,
                "error": save_error or self.error,
                "seconds": round(self.samples / RATE, 2),
                "disconnected_at": self.disconnected_at,
                "segments": len(segs),
                "live_ok": counts["ok"],
                "live_failed": counts["failed"],
                "live_skipped": counts["skipped"],
                "live_pending": counts["pending"],
                "path": str(self.folder / "device.wav"),
            }
            print(f"[capture] stopped meeting={self.meeting_id}: {self.result}")
            return self.result

    # ---- status ----

    def status(self, since_seq: int | None = None) -> dict[str, Any]:
        self.last_poll = time.monotonic()
        with self.lock:
            out = {
                "active": self.result is None,
                "capture_id": self.id,
                "meeting_id": self.meeting_id,
                "device": self.device_name,
                "mic": self.mic.name if self.mic else None,
                "state": self.state,
                "error": self.error,
                "elapsed_sec": round(time.monotonic() - self.started_mono, 1) if self.result is None else None,
                "saved_sec": round(self.samples / RATE, 1),
                "disconnected_at": self.disconnected_at,
                "level_db": _dbfs(self.level_rms),
                "peak_db": _dbfs(self.level_peak),
                "pending": self.pending,
                "segments": len(self.manifest.get("segments", [])),
                "interim": self.interim,
                "result": self.result,
            }
        meeting = db.get_meeting(self.meeting_id) or {}
        transcript = meeting.get("transcript") or []
        last_seq = transcript[-1]["seq"] if transcript else 0
        out["last_seq"] = last_seq
        if since_seq is None or last_seq != since_seq:
            out["transcript"] = transcript
        return out


# ── 모듈 단위 상태: PC 전체에서 녹음은 하나 ─────────────────


_LOCK = threading.Lock()
_ACTIVE: CaptureSession | None = None
_LAST: dict[int, CaptureSession] = {}


def start(meeting_id: int, device_index: int, mic_index: int | None = None) -> CaptureSession:
    global _ACTIVE
    with _LOCK:
        if _ACTIVE is not None and _ACTIVE.result is None:
            raise BusyError(tr(
                f"회의 #{_ACTIVE.meeting_id}에서 장치 재생음을 녹음하고 있습니다. 먼저 종료하세요.",
                f"Device audio is already being recorded for meeting #{_ACTIVE.meeting_id}. Stop it first.",
            ))
        session = CaptureSession(meeting_id, device_index, mic_index)
        session.start()
        _ACTIVE = session
        _LAST[meeting_id] = session
        return session


def active() -> CaptureSession | None:
    return _ACTIVE if _ACTIVE is not None and _ACTIVE.result is None else None


def session_for(meeting_id: int) -> CaptureSession | None:
    return _LAST.get(meeting_id)


def stop(meeting_id: int) -> dict[str, Any] | None:
    session = _LAST.get(meeting_id)
    return session.stop() if session else None


def forget(meeting_id: int) -> None:
    """회의를 지울 때. 녹음 중이면 멈춥니다."""
    session = _LAST.pop(meeting_id, None)
    if session is not None and session.result is None:
        session.stop()
