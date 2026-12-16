# 2. 설치 · 실행

## 2.1 사전 요구

- Python 3.11+
- (ASR 실사용) Linux + CUDA GPU, ffmpeg, Hugging Face 토큰
- (LLM 분석·챗봇) [Ollama](https://ollama.com) 로컬 모델 (기본 `gemma4:12b`, `ollama pull gemma4:12b`). OpenAI API 키로 바꿔 쓸 수도 있습니다

## 2.2 기본 설치

```powershell
cd C:\Users\Administrator\ryuzy-project
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

## 2.3 ASR 실사용 추가 설치 (Linux+CUDA 권장)

```bash
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124
pip install pyannote.audio qwen-asr vllm soundfile scipy
```

`.env` 설정:

```env
HF_TOKEN=hf_xxx          # pyannote 모델 접근 + 라이선스 동의 필요
ASR_MODEL_PATH=Qwen/Qwen3-ASR-1.7B
ALIGNER_MODEL_PATH=Qwen/Qwen3-ForcedAligner-0.6B
DIARIZE_MODEL_PATH=pyannote/speaker-diarization-community-1
LLM_PROVIDER=ollama      # ollama(기본) | openai
OLLAMA_MODEL=gemma4:12b  # `ollama list`에 있는 이름
# OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
# LLM_TIMEOUT_SEC=300    # 로컬 모델 응답 대기 시간
# OPENAI_API_KEY=sk-xxx  # LLM_PROVIDER=openai일 때만
# SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...  # 기본 채널(선택). 웹 Settings ▸ Webhooks에서 여러 채널 등록 가능
# SLACK_WEB_CHANNELS=false  # 웹에서 채널 등록·삭제 끄기
# TEAMS_ENABLED=true        # Teams Workflows 웹훅 채널 켜기(기본 꺼짐, 회사 Microsoft 365 계정 필요)
ASR_WARMUP=true          # 기동 시 모델 로드(선택)

# 로그인 (필수) — 계정이 없을 때 첫 실행에서 이 관리자 계정을 만듭니다. 만든 뒤에는 DB 비밀번호를 씁니다.
ADMIN_USERNAME=admin     # 비우면 admin
ADMIN_PASSWORD=8자_이상_비밀번호
# SESSION_DAYS=14        # 마지막 사용 후 로그인 유지 일수(쓸 때마다 연장)
# ALLOWED_ORIGINS=http://localhost:5180,https://demo.example.com  # 화면 주소(CSRF·CORS). 배포 주소를 추가
# TRUST_PROXY_HEADERS=true  # Cloudflare Tunnel 등 프록시 뒤에서만
# MCP_API_TOKEN=긴_무작위_값  # MCP 서버가 백엔드를 부를 때 쓰는 토큰(.env 양쪽 같은 값)
# AUTH_REQUIRED=false    # 로컬 개발 전용: 로그인 끄기
# SIGNUP_ENABLED=false  # 로그인 화면의 회원가입 끄기(기본 켜짐)
# SIGNUP_CODE=팀_코드    # 넣으면 이 코드를 아는 사람만 가입. 데모를 밖에 열 때 권장
```

> 화면을 열면 로그인부터 합니다. 첫 계정(관리자)은 위 `ADMIN_*`로 만들어지고, 다른 사람은 로그인 화면의 **Create one**으로 가입합니다. 아직 workspace가 없어 가입한 사람은 모든 회의를 봅니다(자세한 계획: `docs/06-workspaces-plan.md`).

> Windows에서는 vLLM/Qwen3 ASR 지원이 제한적일 수 있습니다.  
> GPU가 없으면 웹 화면에서 **수동 회의록** 또는 **텍스트 힌트**로 LangGraph/MCP 실습이 가능합니다.

## 2.3.1 Windows에서 Qwen3-ASR (vLLM 없이, PyTorch + Transformers)

Windows에서는 vLLM을 쓸 수 없으므로 `Qwen3ASRModel.from_pretrained(..., device_map="cuda:0")` 경로를 씁니다(기본값 `ASR_BACKEND=transformers`).
qwen-asr는 `transformers==4.57.6`을 고정해서, 메인 `.venv`(Whisper·pyannote용 transformers 5.x)에 깔면 그쪽이 내려갑니다.
그래서 별도 폴더 `.qwen-asr-libs`에 설치하고, ASR 프로세스만 그 폴더를 먼저 읽습니다. PyTorch CUDA는 `.venv` 것을 같이 씁니다.

```powershell
.\.venv\Scripts\python.exe -m pip install --target .qwen-asr-libs --no-deps --only-binary=:all: -r requirements-qwen-asr.txt
```

역할 분담:
- 실시간 자막: Backend의 Whisper small (빠름, GPU 약 1.1GB)
- 회의 종료 후 최종 전사: 실시간 발화마다 저장한 음성을 ASR 서버가 Qwen3-ASR 1.7B로 다시 받아 적습니다. 화자·타임스탬프는 그대로, 글자만 바뀝니다. Whisper 글자는 `live_text`에 남습니다.
- 2번 탭 오디오 업로드: pyannote 화자분리 + Qwen3-ASR

RTX 5060 Laptop(8GB)에서 잰 값: Qwen3-ASR 로드 약 20~24초, GPU 약 4.7GB, 7초 발화 전사 약 1.2초(첫 회 3.3초).
Qwen3와 Ollama(gemma4:12b, 약 6.5GB)는 8GB에 함께 올라가지 못하므로, 최종 전사 전에 Ollama 모델을 내리고 전사가 끝나면 Qwen3를 내립니다(`ASR_KEEP_LOADED=false`).

설정:
```env
# ASR_BACKEND=transformers   # transformers(Windows) | vllm(Linux)
# ASR_LANGUAGE=English       # Qwen3 전사 언어 (English | Korean ...)
# FINAL_ASR=true             # 회의 종료 때 Qwen3 최종 전사
# ASR_KEEP_LOADED=false      # GPU가 넉넉하면 true로 두어 매번 로드(20초)를 생략
# KEEP_LIVE_AUDIO=false      # 최종 전사 성공 후 목소리 등록 녹음만 남기고 음성 파일 삭제 (true면 남김)
```

## 2.4 실행

```powershell
# Terminal 1
python -m backend.app.main

# Terminal 2
python -m asr.app.main

# Terminal 3 (처음 한 번: cd web; npm install)
cd web; npm run dev
```

| 서비스 | URL |
|--------|-----|
| Backend | http://127.0.0.1:8000/docs |
| ASR | http://127.0.0.1:8001/health |
| Web | http://localhost:5180 |

한 번에 실행하려면 프로젝트 루트에서 아래를 실행합니다. Backend, ASR, Web을 같이 켜고, `Ctrl+C` 한 번으로 같이 멈춥니다.

```powershell
python scripts/run_all.py
```

샘플 시드: `python scripts/seed_sample.py`

## 2.5 ASR 예열

```powershell
curl -X POST http://127.0.0.1:8001/warmup
```

## 2.6 MCP

`mcp_config.example.json`을 Cursor MCP 설정에 복사하고 `cwd`를 프로젝트 경로로 수정합니다. Backend가 떠 있어야 `analyze_meeting`, `ask_meeting`이 동작합니다.

## 2.6.1 챗봇 확인

1. 웹 화면 **4. 회의 챗봇**에서 예: `API 연동은 언제까지야?`
2. 또는 API:

```powershell
curl -X POST http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" -d "{\"question\":\"API 연동 일정\",\"session_id\":\"class\",\"use_llm\":false}"
```

답변은 설정한 LLM(기본: 로컬 Ollama)이 만듭니다. Ollama가 꺼져 있으면 502와 함께 연결 안내가 나옵니다.

## 2.7 문제 해결

| 증상 | 조치 |
|------|------|
| `Qwen3 ASR 로드 실패` | CUDA/vLLM/qwen-asr, `ASR_MODEL_PATH` 확인 |
| `pyannote 로드 실패` | `HF_TOKEN`, 모델 페이지 라이선스 동의 |
| LLM 요약 실패 | 키 확인 또는 LLM(기본: Ollama) 실행 상태 확인 |
| `ModuleNotFoundError: shared` | 프로젝트 루트에서 실행 |
