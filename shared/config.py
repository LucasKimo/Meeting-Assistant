"""Shared configuration for 류지 프로젝트."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


# ── Service hosts ──────────────────────────────────────────────
BACKEND_HOST = os.getenv("BACKEND_HOST", "127.0.0.1")
BACKEND_PORT = _int("BACKEND_PORT", 8000)
ASR_HOST = os.getenv("ASR_HOST", "127.0.0.1")
ASR_PORT = _int("ASR_PORT", 8001)

BACKEND_URL = os.getenv("BACKEND_URL", f"http://{BACKEND_HOST}:{BACKEND_PORT}")
ASR_URL = os.getenv("ASR_URL", f"http://{ASR_HOST}:{ASR_PORT}")

# ── 로그인 (backend/app/auth.py, docs/06-workspaces-plan.md) ───────
# 계정이 하나도 없을 때 서버 시작 시 이 값으로 사이트 관리자를 만듭니다(그 뒤로는 DB 비밀번호 사용).
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip() or "admin"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
# 마지막 사용 후 이 일수 동안 로그인 유지(쓸 때마다 연장).
SESSION_DAYS = _int("SESSION_DAYS", 14)
# 쿠키 Secure 속성: auto(HTTPS일 때만) | true | false
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "auto").strip().lower()
# false면 로그인 검사를 끕니다. 로컬 개발 전용(서버가 경고를 출력).
AUTH_REQUIRED = os.getenv("AUTH_REQUIRED", "true").strip().lower() not in ("0", "false", "no", "off")
# 화면 주소(Origin). 상태를 바꾸는 요청은 같은 주소이거나 이 목록에 있어야 합니다(CSRF 방지).
ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:5180,http://127.0.0.1:5180,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if o.strip()
]
# Cloudflare Tunnel 등 프록시 뒤에서만 true: 접속자 IP·HTTPS 여부를 프록시 헤더에서 읽습니다.
TRUST_PROXY_HEADERS = os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() in ("1", "true", "yes", "on")
# MCP 서버 같은 프로그램용 토큰(Authorization: Bearer ...). 비우면 사용 안 함.
MCP_API_TOKEN = os.getenv("MCP_API_TOKEN", "").strip()
# MCP 토큰 요청이 쓸 계정(그 계정의 데이터만 보임). 비우면 첫 사이트 관리자.
MCP_USERNAME = os.getenv("MCP_USERNAME", "").strip()
# 회원가입. SIGNUP_ENABLED=false면 가입 화면을 끕니다(계정은 관리자만).
# SIGNUP_CODE를 넣으면 그 코드를 아는 사람만 가입합니다(데모 링크가 퍼져도 아무나 못 들어오게).
SIGNUP_ENABLED = _bool("SIGNUP_ENABLED", True)
SIGNUP_CODE = os.getenv("SIGNUP_CODE", "").strip()

# ── Storage ────────────────────────────────────────────────────
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(ROOT_DIR / "data" / "meeting.db")))
if not DATABASE_PATH.is_absolute():
    DATABASE_PATH = ROOT_DIR / DATABASE_PATH

UPLOAD_DIR = ROOT_DIR / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

# ── Qwen3 ASR + pyannote ───────────────────────────────────────
# ASR_MODEL_PATH: 글자로 바꾸는 모델. DIARIZE_MODEL_PATH: 누가 언제 말했는지.
# HF_TOKEN: pyannote 모델 카드 동의 계정의 Hugging Face 토큰.
# MIN_SEGMENT_SEC보다 짧은 화자 구간은 버리고, MERGE_GAP_SEC 안의 같은 화자는 한 구간으로 붙입니다.
ASR_MODEL_PATH = os.getenv("ASR_MODEL_PATH", "Qwen/Qwen3-ASR-1.7B")
DIARIZE_MODEL_PATH = os.getenv(
    "DIARIZE_MODEL_PATH", "pyannote/speaker-diarization-community-1"
)
HF_TOKEN = os.getenv("HF_TOKEN", "").strip()
# ASR_BACKEND: Qwen3-ASR 실행 방식.
#   transformers (기본): PyTorch + Hugging Face Transformers. Windows에서 동작합니다.
#     qwen-asr는 transformers==4.57.6을 고정하므로, 메인 .venv(transformers 5.x)를 건드리지 않게
#     QWEN_ASR_LIBS 폴더에 따로 설치하고 ASR 프로세스만 그 폴더를 앞에 둡니다(asr/app/core/qwen_env.py).
#   vllm: Qwen3ASRModel.LLM(...) 경로. Linux + vLLM 전용.
ASR_BACKEND = os.getenv("ASR_BACKEND", "transformers").strip().lower()
QWEN_ASR_LIBS = Path(os.getenv("QWEN_ASR_LIBS", str(ROOT_DIR / ".qwen-asr-libs")))
ASR_DTYPE = os.getenv("ASR_DTYPE", "bfloat16").strip().lower()
# ASR_KEEP_LOADED: false(기본)면 전사가 끝날 때마다 Qwen3를 GPU에서 내립니다.
#   8GB GPU에서는 Qwen3(약 4.7GB)와 Ollama(약 6.5GB, LLM_PROVIDER=ollama일 때)가 함께 올라갈 수 없기 때문입니다.
ASR_KEEP_LOADED = _bool("ASR_KEEP_LOADED", False)
# FINAL_ASR: 회의 종료 때 실시간(Whisper) 발화를 저장된 음성으로 Qwen3가 다시 받아 적을지.
FINAL_ASR = _bool("FINAL_ASR", True)
# KEEP_LIVE_AUDIO: false(기본)면 최종 전사가 성공한 뒤 그 회의의 음성 파일을 지우고
#   목소리 등록 녹음(화자 구분에 필요)만 남깁니다. true면 문장 음성도 남깁니다.
KEEP_LIVE_AUDIO = _bool("KEEP_LIVE_AUDIO", False)
GPU_MEMORY_UTILIZATION = _float("GPU_MEMORY_UTILIZATION", 0.55)
MAX_MODEL_LEN = _int("MAX_MODEL_LEN", 4096)
# 파일 전사(Qwen3-ASR) 언어. "English" | "Korean" 등
ASR_LANGUAGE = os.getenv("ASR_LANGUAGE", "English")
MIN_SEGMENT_SEC = _float("MIN_SEGMENT_SEC", 0.8)
MERGE_GAP_SEC = _float("MERGE_GAP_SEC", 0.5)

# ── LangGraph / LLM / Slack ────────────────────────────────────
# LLM_PROVIDER: 요약·결정·액션·챗봇 답변에 쓸 LLM. 기본은 OpenAI.
#   openai(기본): OPENAI_API_KEY + OPENAI_MODEL.
#   ollama(선택): OLLAMA_BASE_URL(OpenAI 호환 /v1)의 OLLAMA_MODEL. 키가 필요 없지만 느려서 지금은 쓰지 않습니다.
#   둘 다 shared/llm.py가 openai SDK의 Chat Completions로 부릅니다.
# SLACK_WEBHOOK_URL: Incoming Webhook 주소 (https://hooks.slack.com/services/...).
#   발급: api.slack.com/apps → Create New App → Incoming Webhooks On
#   → Add New Webhook to Workspace → 채널 선택 → URL을 .env에만 붙여 넣고 Backend 재시작.
#   채팅·깃에 붙이지 않습니다. MCP 도구가 아니라 Backend 슬랙 API가 이 값을 읽습니다.
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.6-luna")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai").strip().lower()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").strip()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:12b").strip()
LLM_TIMEOUT_SEC = _float("LLM_TIMEOUT_SEC", 300.0)  # 로컬 모델은 느릴 수 있습니다
# 한 번의 답에서 만들 최대 토큰 수. 로컬 모델이 같은 말을 반복하며 끝나지 않는 것을 막습니다.
LLM_MAX_TOKENS = _int("LLM_MAX_TOKENS", 1500)
LLM_MODEL = OLLAMA_MODEL if LLM_PROVIDER == "ollama" else OPENAI_MODEL
# DEFAULT_LANG: 화면이 X-Lang 헤더를 보내지 않을 때(MCP, curl 등) 오류 문구·챗봇 답·분석 결과의 언어. ko | en
DEFAULT_LANG = os.getenv("DEFAULT_LANG", "ko").strip().lower()[:2] or "ko"
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "").strip()
# SLACK_WEB_CHANNELS: 웹 화면(챗봇 탭)에서 웹훅 채널을 등록·삭제할 수 있게 할지.
#   로그인이 없으므로 인터넷에 공개할 때는 false로 두세요(보내기·목록 조회는 계속 됩니다).
SLACK_WEB_CHANNELS = _bool("SLACK_WEB_CHANNELS", True)
# TEAMS_ENABLED: Teams Workflows 웹훅 채널(backend/app/teams_export.py)을 쓸지. 기본 꺼짐.
#   Workflows를 쓸 수 있는 회사(Microsoft 365) 계정이 있을 때 true로. 꺼져 있으면 Teams 주소는
#   등록되지 않고, 이미 등록된 Teams 채널은 목록에서 숨기고 보내지 않습니다.
TEAMS_ENABLED = _bool("TEAMS_ENABLED", False)

# ── 메일 (backend/app/mailer.py: 회원가입 인증 코드) ─────────────
# SMTP 메일 서버. SMTP_HOST와 보내는 주소(SMTP_FROM 또는 SMTP_USER)가 있어야 보냅니다.
# 없으면 개발용으로 코드를 서버 창에만 출력합니다(가입자 화면에는 안 보임).
# Gmail: SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_USER=보내기용 Gmail, SMTP_PASSWORD=앱 비밀번호(16자리).
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = _int("SMTP_PORT", 587)
# starttls(587) | ssl(465) | none
SMTP_SECURITY = (os.getenv("SMTP_SECURITY", "starttls").strip().lower() or "starttls")
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "").strip()  # 비우면 "Meetcap <SMTP_USER>"
# 회의 메일(backend/app/email_export.py): 한 통에 받는 사람 수 한도, 계정당 시간당 보낼 수 있는 통 수.
# 앱 공용 메일 계정으로 아무 주소에나 보낼 수 있으므로 스팸 창구가 되지 않게 막습니다.
EMAIL_MAX_RECIPIENTS = _int("EMAIL_MAX_RECIPIENTS", 20)
EMAIL_SENDS_PER_HOUR = _int("EMAIL_SENDS_PER_HOUR", 20)

# ── 실시간 회의: 목소리 지문 + Whisper ─────────────────────────
# 파일 업로드용 pyannote/Qwen3와 별도입니다.
# SPEAKER_EMBEDDING_MODEL이 목소리를 벡터로 만들고, 코사인 유사도가
# SPEAKER_MATCH_THRESHOLD 이상인 등록 이름을 붙입니다. 글자는 WHISPER_MODEL이 만듭니다.
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "openai/whisper-small")
# 실시간 인식 언어: "english" | "korean" | "auto"(문장마다 감지). 목소리 등록 문장도 이 언어로 바뀝니다.
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "english").strip().lower()
SPEAKER_EMBEDDING_MODEL = os.getenv(
    "SPEAKER_EMBEDDING_MODEL", "hbredin/wespeaker-voxceleb-resnet34-LM"
)
SPEAKER_MATCH_THRESHOLD = _float("SPEAKER_MATCH_THRESHOLD", 0.5)
# 자동 화자(Speaker 1, 2…): 등록 목소리와 안 맞는 발화를 지문끼리 묶어 번호를 붙입니다.
# AUTO_SPEAKER_THRESHOLD 이상이면 같은 사람, AUTO_SPEAKER_MIN_SEC보다 짧은 발화는 새 번호를 만들지 않고
# AUTO_SPEAKER_WEAK_THRESHOLD 이상인 가장 가까운 번호에 붙습니다(아니면 미확인).
AUTO_SPEAKERS = _bool("AUTO_SPEAKERS", True)
AUTO_SPEAKER_THRESHOLD = _float("AUTO_SPEAKER_THRESHOLD", 0.5)
AUTO_SPEAKER_WEAK_THRESHOLD = _float("AUTO_SPEAKER_WEAK_THRESHOLD", 0.3)
AUTO_SPEAKER_MIN_SEC = _float("AUTO_SPEAKER_MIN_SEC", 1.5)
# 장치 녹음 회의를 끝낼 때 원본(device.wav)을 pyannote로 다시 나눠 화자 번호를 바로잡을지.
FINAL_DIARIZE = _bool("FINAL_DIARIZE", True)
VOICE_DIR = Path(os.getenv("VOICE_DIR", str(ROOT_DIR / "data" / "voices")))  # 목소리 등록·실시간 발화 음성
VOICE_DIR.mkdir(parents=True, exist_ok=True)

# ── 장치 재생음 녹음 (Windows WASAPI loopback) ─────────────────
# 같은 PC에서 재생되는 소리(Firefox 강의, Zoom·Teams 등)를 백엔드가 직접 녹음합니다.
# Windows + PyAudioWPatch에서만 동작하고, /api/v1/capture/* 는 로컬 앱의 요청만 받습니다.
SYSTEM_AUDIO_CAPTURE = _bool("SYSTEM_AUDIO_CAPTURE", True)
# 원본 녹음(device.wav)과 발화 조각(segments/)을 두는 곳. 회의별 폴더가 생깁니다.
CAPTURE_DIR = Path(os.getenv("CAPTURE_DIR", str(ROOT_DIR / "data" / "captures")))
# 녹음 제어 API를 부를 수 있는 웹 화면 주소(Origin). 쉼표로 구분합니다.
CAPTURE_ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.getenv(
        "CAPTURE_ALLOWED_ORIGINS",
        "http://localhost:5180,http://127.0.0.1:5180,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if o.strip()
]
# 테스트 전용. CAPTURE_FAKE_DEVICE=<wav 경로>면 실제 장치 대신 그 파일을 실시간 속도로 흘립니다.
# CAPTURE_TEST_FAIL_LIVE=1,3 이면 그 번호의 조각에서 실시간(Whisper) 전사를 일부러 실패시킵니다.
CAPTURE_FAKE_DEVICE = os.getenv("CAPTURE_FAKE_DEVICE", "").strip()
# 테스트 전용. CAPTURE_FAKE_MIC=<wav 경로>면 '마이크도 함께' 목록에 가짜 마이크가 생기고 그 파일을 흘립니다.
CAPTURE_FAKE_MIC = os.getenv("CAPTURE_FAKE_MIC", "").strip()
CAPTURE_TEST_FAIL_LIVE = {
    int(x) for x in os.getenv("CAPTURE_TEST_FAIL_LIVE", "").split(",") if x.strip().isdigit()
}
