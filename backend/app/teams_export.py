"""Microsoft Teams 채널로 보내기. 전송 수단은 Teams Workflows 웹훅입니다.

이론
----
Teams의 Workflows(Power Automate) 앱에서 "웹훅 요청을 받으면 채널에 게시" 흐름을 만들면
주소가 하나 생깁니다. 그 주소로 Adaptive Card JSON을 POST하면 흐름이 카드를 채널에 올립니다.
슬랙 Incoming Webhook과 같은 "한 방향 출구"입니다. (예전 Office 365 커넥터 웹훅은
Microsoft가 종료하는 중이라 쓰지 않습니다.)

요청 본문:
    {"type": "message",
     "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                      "content": { Adaptive Card 1.4 }}]}
성공하면 보통 202 Accepted가 옵니다.

설정 (비밀번호처럼 다룰 것)
--------------------------
1. Teams에서 보낼 채널 → ⋯ → Workflows.
2. "Post to a channel when a webhook request is received" 템플릿을 고르고 만듭니다.
3. 마지막 화면의 주소(https://….logic.azure.com/workflows/… 또는
   https://….environment.api.powerplatform.com/…/workflows/…)를 복사합니다.
   주소 끝의 sig= 값이 비밀번호 역할을 합니다. 채팅이나 깃에 붙이지 않습니다.
4. 웹 화면 Settings ▸ Webhooks에 이름과 함께 붙여 넣습니다. 슬랙 채널과 같은 목록에
   들어가고, 주소 모양으로 종류(kind='teams')가 정해집니다. .env 기본 채널은 없습니다.

보안 규칙 (슬랙과 같음)
  - 위 두 호스트의 Workflows 주소 모양만 받습니다(SSRF 방지). 리다이렉트도 따라가지 않습니다.
  - 주소 원문은 API 응답·오류 문구·로그에 넣지 않습니다. 화면에는 mask_webhook() 결과만 갑니다.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from shared.i18n import tr

_HOST_RE = re.compile(
    r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.(logic\.azure\.com|environment\.api\.powerplatform\.com)$"
)
_PATH_RE = re.compile(
    r"^(/powerautomate/automations/direct)?/workflows/[A-Za-z0-9-]+/triggers/manual/paths/invoke/?$"
)


def is_webhook(url: str) -> bool:
    """Teams Workflows 웹훅 주소 모양이면 True."""
    cleaned = (url or "").strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    try:
        parts = urlsplit(cleaned)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or parts.fragment:
        return False
    if port not in (None, 443):
        return False
    if not _HOST_RE.fullmatch((parts.hostname or "").lower()):
        return False
    if not _PATH_RE.fullmatch(parts.path):
        return False
    return bool(parse_qs(parts.query).get("sig"))


def validate_webhook(url: str) -> str:
    """Teams Workflows 웹훅 주소만 통과시킵니다. 틀리면 ValueError (주소 원문은 문구에 넣지 않음)."""
    cleaned = (url or "").strip()
    if not is_webhook(cleaned):
        raise ValueError(
            tr(
                "Teams Workflows 웹훅 주소가 아닙니다.",
                "That is not a Teams Workflows webhook URL.",
            )
        )
    return cleaned


def mask_webhook(url: str) -> str:
    """sig 값은 보이지 않게, 흐름(workflow) ID 끝 4자리만 보여 줍니다."""
    try:
        path = urlsplit(url).path
    except ValueError:
        path = ""
    match = re.search(r"/workflows/([A-Za-z0-9-]+)", path)
    tail = match.group(1)[-4:] if match else "????"
    return f"teams workflow …/{tail}"


# ── Adaptive Card ───────────────────────────────────────────────

# Teams 카드 마크다운은 굵게(**), 기울임(_), 링크([글](주소)), 목록만 해석합니다.
# 그 문법에 쓰이는 글자만 백슬래시로 막습니다(괄호 등은 그대로 두어야 \( 처럼 보이지 않음).
_MD_SPECIAL = re.compile(r"([\\*_\[\]])")


def escape_md(text: str) -> str:
    """사용자·회의 글이 굵게·링크 같은 카드 마크다운으로 해석되지 않고 글자 그대로 보이게 합니다."""
    return _MD_SPECIAL.sub(r"\\\1", text)


def _text(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "TextBlock", "text": escape_md(text), "wrap": True, **extra}


def _card(body: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "msteams": {"width": "Full"},
                    "body": body,
                },
            }
        ],
    }


MAX_CARD_CHARS = 3500


def meeting_card(message: dict[str, Any]) -> dict[str, Any]:
    """slack_export.build_meeting_message()의 결과를 카드로. 줄마다 TextBlock 하나(줄바꿈 해석 차이 회피)."""
    body: list[dict[str, Any]] = [_text(message["title"], size="Large", weight="Bolder")]
    budget = MAX_CARD_CHARS - len(message["title"])
    if message.get("agenda"):
        line = f"{tr('안건', 'Agenda')}: {message['agenda']}"
        body.append(_text(line, isSubtle=True, spacing="Small"))
        budget -= len(line)
    for section in message["sections"]:
        heading = section["heading"] + (f" {section['note']}" if section.get("note") else "")
        body.append(_text(heading, weight="Bolder", spacing="Medium", separator=True))
        budget -= len(heading)
        for line in section["lines"]:
            if budget <= 0:
                body.append(_text("…", spacing="None"))
                return _card(body)
            line = line[: max(budget, 1)]
            body.append(_text(line, spacing="None" if line.startswith("• ") else "Small"))
            budget -= len(line)
    return _card(body)


def text_card(text: str) -> dict[str, Any]:
    """직접 쓴 메시지(/message)를 글자 그대로 담은 카드."""
    return _card([_text(line) if line.strip() else _text(" ") for line in text.splitlines() or [text]])


# ── 전송 ────────────────────────────────────────────────────────


def send(webhook: str, payload: dict[str, Any]) -> None:
    try:
        response = httpx.post(webhook, json=payload, timeout=20.0, follow_redirects=False)
    except httpx.HTTPError as exc:
        # httpx 예외 문구에는 요청 주소(sig 포함)가 들어갈 수 있어 그대로 내보내지 않습니다.
        raise RuntimeError(
            tr(
                f"Teams에 연결하지 못했습니다 ({type(exc).__name__}).",
                f"Could not reach Teams ({type(exc).__name__}).",
            )
        ) from None
    if response.status_code >= 400:
        hint = (
            tr(
                " 흐름(Workflow)이 꺼졌거나 삭제되었거나 주소가 틀렸을 수 있습니다.",
                " The workflow may be turned off, deleted, or the URL is wrong.",
            )
            if response.status_code in (401, 403, 404, 410)
            else ""
        )
        raise RuntimeError(
            tr(
                f"Teams가 전송을 거부했습니다 ({response.status_code}).{hint}",
                f"Teams rejected the message ({response.status_code}).{hint}",
            )
        )
