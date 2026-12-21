# 2. 설치 · 실행

## 2.1 사전 요구

- Python 3.11+
- (ASR 실사용) Linux + CUDA GPU, ffmpeg, Hugging Face 토큰
- (LLM 분석·챗봇) OpenAI API 키 (기본, `OPENAI_API_KEY`). 로컬 [Ollama](https://ollama.com)로 바꿔 쓸 수도 있습니다(선택, `LLM_PROVIDER=ollama`, `ollama pull gemma4:12b`)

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
LLM_PROVIDER=openai      # openai(기본) | ollama
OPENAI_API_KEY=sk-xxx    # LLM_PROVIDER=openai일 때 필요
# OPENAI_MODEL=gpt-5.6-luna
# OLLAMA_MODEL=gemma4:12b  # LLM_PROVIDER=ollama일 때만. `ollama list`에 있는 이름
# OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
# LLM_TIMEOUT_SEC=300    # LLM 응답 대기 시간
# SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...  # 기본 채널(선택). 웹 Settings ▸ Slack에서 여러 채널 등록 가능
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
# 메일(가입 인증 6자리 코드 + Summary의 Send by Email 회의 메일 공용).
# 비우면 가입 코드는 백엔드 창에만 출력되고, 회의 메일은 보낼 수 없음(개발용)
# SMTP_HOST=smtp.gmail.com
# SMTP_PORT=587
# SMTP_USER=meetcap.noreply@gmail.com     # 보내기용 Gmail
# SMTP_PASSWORD=abcdefghijklmnop          # 그 계정의 앱 비밀번호 16자리(공백 없이)
# SMTP_FROM=Meetcap <meetcap.noreply@gmail.com>   # 선택
# EMAIL_MAX_RECIPIENTS=20   # 회의 메일 한 통에 받는 사람 수 한도
# EMAIL_SENDS_PER_HOUR=20   # 계정당 시간당 회의 메일 수 한도(스팸 창구 방지)
```

> **가입 인증 메일 설정 (Gmail, 운영자가 한 번만)**  
> 가입하는 사람은 아무 설정 없이 메일로 받은 6자리 코드만 입력합니다. 앱 비밀번호는 *보내는* 계정 하나에서만 만듭니다.
> 1. 보내기용 Gmail 계정을 하나 준비합니다(개인 메인 계정보다 별도 계정 권장: 가입자에게 보낸 사람으로 보임).
> 2. 그 계정에서 Google 계정 ▸ 보안 ▸ **2단계 인증**을 켭니다(앱 비밀번호의 전제 조건).
> 3. https://myaccount.google.com/apppasswords 에서 앱 이름(예: Meetcap)을 넣고 만들면 16자리가 나옵니다.
> 4. 위 `SMTP_*`를 `.env`에 넣고 백엔드를 다시 켭니다. 무료 Gmail은 하루 약 500통까지 보낼 수 있습니다.
>
> 코드는 10분 동안 유효하고, 5번 틀리면 가입을 처음부터 다시 해야 합니다. 재발송은 60초 간격입니다.
>
> **회의 메일 (Summary ▸ Send by Email)**: 같은 `SMTP_*` 설정을 씁니다. Settings ▸ Email에 주소록(계정마다 따로)을
> 저장해 두고, Summary에서 체크하거나 주소를 직접 적어 요약·결정·할 일을 메일 한 통으로 보냅니다(받는 사람 모두 To).
> 보내는 주소는 위 SMTP 계정, 답장(Reply-To)은 보낸 사람 계정의 이메일로 갑니다. 코드는 `backend/app/email_export.py`.

> 화면을 열면 로그인부터 합니다. 첫 계정(관리자)은 위 `ADMIN_*`로 만들어지고, 다른 사람은 로그인 화면의 **Create one**으로 가입합니다. 데이터는 계정별이라 각자 자기 회의만 봅니다. 팀이 함께 보는 workspace는 아직 없습니다(계획: `docs/06-workspaces-plan.md`).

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
`LLM_PROVIDER=ollama`일 때는 Qwen3와 Ollama(gemma4:12b, 약 6.5GB)가 8GB에 함께 올라가지 못하므로, 최종 전사 전에 Ollama 모델을 내리고 전사가 끝나면 Qwen3를 내립니다(`ASR_KEEP_LOADED=false`).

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

답변은 설정한 LLM(기본: OpenAI)이 만듭니다. LLM에 닿지 못하면(키 없음, Ollama 꺼짐 등) 502와 함께 안내가 나옵니다.

## 2.6.2 자동 테스트

설치할 것 없이 돌아갑니다. 진짜 DB(`data/meeting.db`)는 건드리지 않고 임시 폴더 DB를 씁니다.

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -t .   # 백엔드
cd web; npm test                                            # 화면 로직 (Node 24 이상)
```

## 2.7 문제 해결

| 증상 | 조치 |
|------|------|
| `Qwen3 ASR 로드 실패` | CUDA/vLLM/qwen-asr, `ASR_MODEL_PATH` 확인 |
| `pyannote 로드 실패` | `HF_TOKEN`, 모델 페이지 라이선스 동의 |
| LLM 요약 실패 | `.env`의 `OPENAI_API_KEY` 확인(Ollama를 쓰면 실행 상태 확인) |
| `ModuleNotFoundError: shared` | 프로젝트 루트에서 실행 |
