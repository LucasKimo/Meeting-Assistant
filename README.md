# 류지 프로젝트

여러 사람의 목소리를 모아 화자를 나누고, 회의록과 할 일을 만드는 회의 어시스턴트입니다.

| 구성요소 | 기술 |
|----------|------|
| Frontend | **React + TypeScript** (Vite, `web/`) |
| Backend | **FastAPI + LangGraph** (분석 + 회의 챗봇) |
| ASR | **Qwen3 ASR + pyannote** diarization |
| Tooling | **MCP** server |
| Storage | SQLite |

## 빠른 시작

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# ASR 실사용 시 (Linux+CUDA 권장)
# pip install qwen-asr vllm torch torchaudio pyannote.audio

copy .env.example .env
# HF_TOKEN, 모델 경로를 .env에 설정
# LLM은 기본으로 OpenAI를 씁니다: .env에 OPENAI_API_KEY=sk-... (모델은 OPENAI_MODEL)
# 로컬 Ollama를 쓰려면(선택, 느림) LLM_PROVIDER=ollama, OLLAMA_MODEL=gemma4:12b (ollama pull gemma4:12b)

# 웹 프론트엔드 의존성 (Node.js 20+ 필요, 처음 한 번)
cd web; npm install; cd ..

# 한 번에 실행 (Backend :8000, ASR :8001, Web :5180)
python scripts/run_all.py
# 종료는 Ctrl+C. 세 프로세스를 함께 멈춥니다.

# 터미널을 나눠 실행할 때
python -m backend.app.main     # :8000
python -m asr.app.main         # :8001
cd web; npm run dev           # :5180 (/api → :8000, /asr → :8001 프록시)
```

문서: [`docs/`](docs/)

## 파이프라인

```
오디오 → pyannote 화자분리 → Qwen3 세그먼트 ASR → SQLite
회의록 → LangGraph 분석 → 요약/결정/액션 → MCP Tools
질문 → LangGraph 챗봇(retrieve → answer) → 회의록 근거 답변
```
