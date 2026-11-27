"""요청 한 번 동안의 화면 언어(ko | en)와, 사용자에게 보이는 문구 고르기.

웹 화면이 모든 요청에 X-Lang 헤더(ko 또는 en)를 붙입니다. backend/app/main.py의
미들웨어가 그 값을 ContextVar에 넣고, 오류 문구·슬랙 메시지·LLM 프롬프트는
tr("한국어", "English")로 현재 언어 쪽을 고릅니다.

ContextVar는 요청마다 따로 잡히고, FastAPI가 동기 함수를 스레드에서 돌릴 때도
값이 그대로 따라갑니다(anyio가 컨텍스트를 복사). 헤더가 없으면 DEFAULT_LANG입니다.
"""

from __future__ import annotations

from contextvars import ContextVar, Token

from shared import config

SUPPORTED = ("ko", "en")

_lang: ContextVar[str] = ContextVar("ui_lang", default=config.DEFAULT_LANG)


def normalize(raw: str | None) -> str:
    """'en-US', 'EN', 'ko-KR' 같은 값을 ko/en으로. 모르면 기본 언어."""
    value = (raw or "").strip().lower()[:2]
    return value if value in SUPPORTED else config.DEFAULT_LANG


def get_lang() -> str:
    return _lang.get()


def set_lang(lang: str | None) -> Token:
    return _lang.set(normalize(lang))


def reset_lang(token: Token) -> None:
    _lang.reset(token)


def is_en() -> bool:
    return get_lang() == "en"


def tr(ko: str, en: str) -> str:
    """현재 언어에 맞는 문구. 호출하는 쪽에서 f-string으로 두 언어를 모두 채워 넘깁니다."""
    return en if is_en() else ko
