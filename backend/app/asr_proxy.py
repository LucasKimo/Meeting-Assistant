"""화면 → ASR 서버(:8001) 중계. 로그인 확인을 거친 요청만 ASR로 넘깁니다(docs/06-workspaces-plan.md 1단계).

예전에는 화면이 Vite 프록시 /asr/* 로 ASR 서버를 직접 불렀습니다. ASR 서버에는 로그인이 없으므로,
이제 화면은 /api/v1/asr/* 만 부르고(백엔드의 auth_middleware가 로그인 확인) 백엔드가 아래 허용 경로만 넘깁니다.
ASR 서버는 127.0.0.1에만 열어 두고 밖으로 공개하지 않습니다(ASR_HOST).
"""

from __future__ import annotations

import json

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from shared import config

router = APIRouter(prefix="/api/v1/asr", tags=["asr"])

# ASR 작업 id → 작업을 만든 계정(users.id). 업로드한 녹음의 전사 결과는 만든 사람만 받습니다.
_JOB_OWNER: dict[str, int] = {}


def _uid(request: Request) -> int:
    user = getattr(request.state, "user", None) or {}
    return int(user.get("id") or 0)

# 업로드 전사는 길게 걸릴 수 있습니다(동기 /transcribe). 잡 API는 바로 job_id를 돌려줍니다.
_TIMEOUT = httpx.Timeout(connect=10.0, read=3600.0, write=3600.0, pool=10.0)


async def _forward(request: Request, method: str, path: str) -> Response:
    url = f"{config.ASR_URL.rstrip('/')}{path}"
    headers = {"x-lang": request.headers.get("x-lang", "")}
    if request.headers.get("content-type"):
        headers["content-type"] = request.headers["content-type"]
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            if method == "GET":
                resp = await client.get(url, headers=headers)
            else:
                # 업로드 파일을 메모리에 다 모으지 않고 흘려 보냅니다.
                resp = await client.post(url, headers=headers, content=request.stream())
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach the ASR service ({type(exc).__name__}).") from None
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "application/json"),
    )


@router.post("/transcribe")
async def transcribe(request: Request):
    return await _forward(request, "POST", "/transcribe")


@router.post("/jobs/transcribe")
async def transcribe_job(request: Request):
    resp = await _forward(request, "POST", "/jobs/transcribe")
    if resp.status_code < 400:
        try:
            job_id = json.loads(resp.body).get("job_id")
        except (ValueError, AttributeError):
            job_id = None
        if job_id:
            _JOB_OWNER[str(job_id)] = _uid(request)
    return resp


@router.get("/jobs/{job_id}")
async def transcribe_job_status(job_id: str, request: Request):
    # 남이 만든 작업(또는 백엔드를 다시 켜기 전 작업)은 "없음"과 똑같이 답합니다.
    if not job_id.replace("-", "").isalnum() or _JOB_OWNER.get(job_id) != _uid(request):
        raise HTTPException(status_code=404, detail="job not found")
    return await _forward(request, "GET", f"/jobs/{job_id}")
