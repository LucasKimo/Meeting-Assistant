"""LLM 호출 한 곳. 분석 노드와 챗봇이 모두 여기를 거칩니다.

이론 — Ollama를 openai SDK로 부르는 이유
---------------------------------------
Ollama는 OpenAI와 같은 모양의 API를 /v1 아래에 엽니다(Chat Completions 호환).
그래서 openai 파이썬 SDK에서 base_url만 Ollama로 바꾸면 코드가 그대로 동작합니다.
API 키는 검사하지 않지만 SDK가 빈 값을 거부하므로 "ollama"라는 자리표시 값을 넣습니다.

LLM_PROVIDER(기본 openai)로 고릅니다. openai는 OPENAI_API_KEY가 필요하고, ollama(선택)는 키 없이 로컬에서 돕니다.
json_mode=True이면 response_format=json_object를 보내 모델이 JSON만 내도록 강제합니다.
작은 로컬 모델은 JSON 앞뒤에 설명을 덧붙이는 경우가 있어 이 옵션이 파싱 실패를 줄입니다.
"""

from __future__ import annotations

from typing import Any

from shared import config
from shared.i18n import tr


def provider() -> str:
    return config.LLM_PROVIDER


def is_configured() -> bool:
    if provider() == "ollama":
        return bool(config.OLLAMA_BASE_URL and config.OLLAMA_MODEL)
    return bool(config.OPENAI_API_KEY)


def describe() -> dict[str, Any]:
    info: dict[str, Any] = {
        "provider": provider(),
        "model": config.LLM_MODEL,
        "configured": is_configured(),
    }
    if provider() == "ollama":
        info["base_url"] = config.OLLAMA_BASE_URL
    return info


def get_client():
    from openai import OpenAI

    if provider() == "ollama":
        return OpenAI(
            base_url=config.OLLAMA_BASE_URL,
            api_key="ollama",
            timeout=config.LLM_TIMEOUT_SEC,
            max_retries=0,
        )
    if provider() == "openai":
        if not config.OPENAI_API_KEY:
            raise RuntimeError(
                tr(
                    "OPENAI_API_KEY가 없습니다. .env에 키를 설정하거나 LLM_PROVIDER=ollama로 바꾼 뒤 "
                    "서버를 다시 시작하세요.",
                    "OPENAI_API_KEY is not set. Add it to .env or set LLM_PROVIDER=ollama, "
                    "then restart the server.",
                )
            )
        return OpenAI(api_key=config.OPENAI_API_KEY, timeout=config.LLM_TIMEOUT_SEC)
    raise RuntimeError(
        tr(
            f"알 수 없는 LLM_PROVIDER: {provider()!r} (ollama 또는 openai)",
            f"Unknown LLM_PROVIDER: {provider()!r} (use ollama or openai)",
        )
    )


def unload_local_model() -> bool:
    """Ollama가 GPU에 올려 둔 모델을 내립니다(keep_alive=0). 다른 GPU 작업 전에 자리를 비울 때 씁니다.

    실패해도 조용히 넘어갑니다. 다음 LLM 호출이 모델을 다시 올립니다.
    """
    if provider() != "ollama":
        return False
    import httpx

    base = config.OLLAMA_BASE_URL.rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    try:
        httpx.post(f"{base}/api/generate", json={"model": config.OLLAMA_MODEL, "keep_alive": 0}, timeout=15.0)
        return True
    except Exception:  # noqa: BLE001
        return False


def _friendly(exc: Exception) -> Exception:
    """Ollama에서 흔한 실패를 바로 고칠 수 있는 안내로 바꿉니다."""
    import openai

    if provider() != "ollama":
        return exc
    if isinstance(exc, openai.APIConnectionError):
        return RuntimeError(
            tr(
                f"Ollama 서버({config.OLLAMA_BASE_URL})에 연결할 수 없습니다. "
                "Ollama 앱이나 `ollama serve`가 켜져 있는지 확인하세요.",
                f"Cannot reach the Ollama server ({config.OLLAMA_BASE_URL}). "
                "Check that the Ollama app or `ollama serve` is running.",
            )
        )
    if _is_ollama_crash(exc):
        return RuntimeError(
            tr(
                f"Ollama가 '{config.OLLAMA_MODEL}' 모델을 GPU에 올리다 멈췄습니다(GPU 메모리 부족). "
                "GPU를 쓰는 다른 프로그램을 닫고 다시 시도하거나, .env의 OLLAMA_MODEL을 더 작은 모델로 바꾸세요.",
                f"Ollama crashed while loading '{config.OLLAMA_MODEL}' onto the GPU (not enough GPU memory). "
                "Close other programs using the GPU and retry, or set a smaller OLLAMA_MODEL in .env.",
            )
        )
    if isinstance(exc, openai.NotFoundError):
        return RuntimeError(
            tr(
                f"Ollama에 '{config.OLLAMA_MODEL}' 모델이 없습니다. "
                f"`ollama pull {config.OLLAMA_MODEL}`로 받거나 .env의 OLLAMA_MODEL을 `ollama list`에 있는 이름으로 바꾸세요.",
                f"Ollama has no '{config.OLLAMA_MODEL}' model. Run `ollama pull {config.OLLAMA_MODEL}` "
                "or set OLLAMA_MODEL in .env to a name from `ollama list`.",
            )
        )
    return exc


def _release_local_gpu_cache() -> None:
    """이 프로세스(Whisper·목소리 모델)가 잡고만 있는 GPU 메모리를 드라이버에 돌려줍니다.

    PyTorch는 다 쓴 GPU 메모리를 바로 돌려주지 않고 캐시로 들고 있습니다.
    GPU가 작으면(예: 8GB) Ollama가 모델을 올릴 자리가 모자라 llama-server가 죽습니다.
    torch를 이미 불러온 경우에만 비웁니다(여기서 새로 import하지 않습니다).
    """
    import sys

    torch = sys.modules.get("torch")
    try:
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def _is_ollama_crash(exc: Exception) -> bool:
    import openai

    text = str(exc).lower()
    return isinstance(exc, openai.InternalServerError) and (
        "llama-server" in text or "terminated" in text or "cuda error" in text
    )


def chat(messages: list[dict[str, str]], *, json_mode: bool = False) -> str:
    """Chat Completions 한 번. 응답 텍스트를 돌려줍니다. 비어 있으면 예외."""
    import time

    client = get_client()
    kwargs: dict[str, Any] = {"model": config.LLM_MODEL, "messages": messages}
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if provider() == "ollama":
        kwargs["temperature"] = 0.2
        kwargs["max_tokens"] = config.LLM_MAX_TOKENS
        _release_local_gpu_cache()
    try:
        try:
            resp = client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001
            # GPU 메모리가 빠듯할 때 모델 로드가 가끔 실패합니다. 캐시를 비우고 한 번 더 시도합니다.
            if provider() != "ollama" or not _is_ollama_crash(exc):
                raise
            print(f"[llm] Ollama model load failed, retrying once: {str(exc)[:120]}")
            _release_local_gpu_cache()
            time.sleep(2.0)
            resp = client.chat.completions.create(**kwargs)
    except Exception as exc:  # noqa: BLE001
        friendly = _friendly(exc)
        if friendly is exc:
            raise
        raise friendly from exc
    choice = resp.choices[0]
    content = (choice.message.content or "").strip()
    if not content:
        if choice.finish_reason == "length":
            raise RuntimeError(
                tr(
                    f"LLM({config.LLM_MODEL})이 최대 길이({config.LLM_MAX_TOKENS} 토큰)까지 답을 끝내지 못했습니다. "
                    "질문을 더 짧고 구체적으로 바꿔 보세요.",
                    f"The LLM ({config.LLM_MODEL}) did not finish within {config.LLM_MAX_TOKENS} tokens. "
                    "Try a shorter, more specific question.",
                )
            )
        raise RuntimeError(
            tr(f"LLM({config.LLM_MODEL}) 응답이 비어 있습니다.", f"The LLM ({config.LLM_MODEL}) returned an empty answer.")
        )
    if choice.finish_reason == "length":
        print(f"[llm] answer cut at max_tokens={config.LLM_MAX_TOKENS}")
    return content
