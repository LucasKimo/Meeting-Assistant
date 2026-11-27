"""저장된 회의를 슬랙 채널로 보냅니다. 전송 수단은 Incoming Webhook입니다.

이론
----
Incoming Webhook은 "이 주소로 글자를 POST하면 그 채널에 메시지가 생긴다"는
한 방향 출구입니다. 슬랙의 전체 API(봇 토큰, 채널 목록, 스레드)보다 좁습니다.
회의 결과를 올리기만 하면 되므로 이 범위로 충분합니다.

요청 본문은 JSON 한 조각입니다: {"text": "올릴 글"}.
text 안의 *단어* 는 슬랙 mrkdwn에서 굵은 글씨가 됩니다.
글자 수 상한(아래 3500자)은 웹훅 메시지 한 통이 너무 길어 잘리는 것을 막기 위한 잘라내기입니다.

설정 (비밀번호처럼 다룰 것)
--------------------------
1. https://api.slack.com/apps → Create New App → From scratch.
2. Incoming Webhooks → Activate Incoming Webhooks = On.
3. Add New Webhook to Workspace → 받을 채널 선택 → 허용.
4. 발급된 https://hooks.slack.com/services/... 주소를 복사합니다.
   채팅이나 깃에 붙이지 않습니다. .env 한 곳에만 둡니다.
5. 프로젝트 루트 .env:
       SLACK_WEBHOOK_URL=복사한_주소
6. Backend를 다시 시작합니다. 환경변수는 프로세스 기동 때 읽습니다.
7. 웹 화면(web/)의 슬랙 보내기 버튼이 POST /api/v1/meetings/{id}/slack 을 호출하고
   그 요청이 이 파일의 post_meeting()으로 들어옵니다.

웹에서 채널 등록 (여러 채널)
---------------------------
챗봇 탭의 "채널 관리"에서 이름 + 웹훅 주소를 등록하면 SQLite slack_channels 표에 저장되고,
보낼 때 드롭다운에서 고릅니다. .env의 SLACK_WEBHOOK_URL은 "기본 채널"로 계속 쓰입니다.

보안 규칙
  - https://hooks.slack.com/services/... 형식만 받습니다. 서버가 아무 주소로나
    요청을 보내게 되는 것(SSRF)을 막기 위해서입니다. 리다이렉트도 따라가지 않습니다.
  - 웹훅 원문은 API 응답·오류 문구·로그에 넣지 않습니다. 화면에는 mask_webhook() 결과만 갑니다.
  - 로그인이 없으므로, 인터넷에 공개할 때는 .env에 SLACK_WEB_CHANNELS=false 를 두어
    웹 등록·삭제를 끄세요. 로그인을 붙이면 등록·삭제는 관리자 전용으로 바꿉니다.

MCP 서버(mcp_server/server.py)에는 슬랙 도구가 없습니다.
Cursor용 조회/분석과, 사람 채널로 올리는 일이 나뉘어 있습니다.
같은 설정 설명은 MCP 서버 파일 맨 위 주석에도 있습니다.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from shared import config, db
from shared.i18n import tr


def format_meeting_message(meeting: dict[str, Any]) -> str:
    title = str(meeting.get("title") or tr("회의", "Meeting"))
    lines = [f"*{title}*"]
    agenda = str(meeting.get("agenda") or "").strip()
    if agenda:
        lines.append(f"{tr('안건', 'Agenda')}: {agenda}")

    summary = str(meeting.get("summary") or "").strip()
    decisions = [str(item) for item in (meeting.get("decisions") or []) if str(item).strip()]
    actions = [item for item in (meeting.get("action_items") or []) if isinstance(item, dict)]
    transcript = list(meeting.get("transcript") or [])

    if summary:
        lines.extend(["", tr("*요약*", "*Summary*"), summary])
    if decisions:
        lines.extend(["", tr("*결정*", "*Decisions*"), *(f"• {item}" for item in decisions)])
    if actions:
        lines.append("")
        lines.append(tr("*액션*", "*Action items*"))
        for item in actions:
            who = str(item.get("assignee") or tr("미정", "Unassigned"))
            task = str(item.get("task") or "").strip()
            if task:
                lines.append(f"• {who}: {task}")
    if not summary and not decisions and not actions:
        if not transcript:
            raise ValueError(
                tr(
                    "보낼 회의 내용이 없습니다. 회의를 진행하거나 회의록을 만든 뒤 보내세요.",
                    "This meeting has nothing to send yet. Hold the meeting or save a transcript first.",
                )
            )
        lines.extend(["", tr("*회의록*", "*Transcript*")])
        for utterance in transcript[:40]:
            speaker = str(utterance.get("speaker") or "?")
            text = str(utterance.get("text") or "").strip()
            if text:
                lines.append(f"{speaker}: {text}")
        if len(transcript) > 40:
            lines.append(tr(f"… 외 {len(transcript) - 40}개", f"… and {len(transcript) - 40} more"))

    return "\n".join(lines)[:3500]


_WEBHOOK_RE = re.compile(
    r"^https://hooks\.slack\.com/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+$"
)


def validate_webhook(url: str) -> str:
    """슬랙 Incoming Webhook 주소만 통과시킵니다. 틀리면 ValueError (주소 원문은 문구에 넣지 않음)."""
    cleaned = (url or "").strip()
    if not _WEBHOOK_RE.fullmatch(cleaned):
        raise ValueError(
            tr(
                "슬랙 Incoming Webhook 주소가 아닙니다. "
                "https://hooks.slack.com/services/... 형식의 주소를 넣으세요.",
                "That is not a Slack Incoming Webhook URL. "
                "Use an address like https://hooks.slack.com/services/...",
            )
        )
    return cleaned


def mask_webhook(url: str) -> str:
    tail = url.rstrip("/")[-4:]
    return f"hooks.slack.com/…/{tail}"


def _public(channel: dict[str, Any]) -> dict[str, Any]:
    """화면에 보낼 모양. webhook_url 원문은 넣지 않습니다."""
    return {
        "id": channel["id"],
        "name": channel["name"],
        "masked": mask_webhook(channel["webhook_url"]),
        "created_at": channel.get("created_at"),
        "default": False,
    }


def _default_channel() -> dict[str, Any] | None:
    url = config.SLACK_WEBHOOK_URL
    if not url:
        return None
    return {
        "id": None,
        "name": tr("기본 채널 (.env)", "Default channel (.env)"),
        "masked": mask_webhook(url),
        "created_at": None,
        "default": True,
    }


def list_channels() -> list[dict[str, Any]]:
    items = [_public(c) for c in db.list_slack_channels()]
    default = _default_channel()
    return ([default] if default else []) + items


def add_channel(name: str, webhook_url: str) -> dict[str, Any]:
    cleaned_name = name.strip().lstrip("#").strip()
    if not cleaned_name:
        raise ValueError(tr("채널 이름을 입력하세요.", "Enter a channel name."))
    url = validate_webhook(webhook_url)
    return _public(db.add_slack_channel(cleaned_name, url))


def _resolve(channel_id: int | None) -> tuple[str, str]:
    """(채널 이름, 웹훅 주소). 없으면 LookupError, 설정이 비거나 틀리면 ValueError."""
    if channel_id is None:
        if not config.SLACK_WEBHOOK_URL:
            raise ValueError(
                tr(
                    "보낼 채널을 고르세요. 기본 채널(.env의 SLACK_WEBHOOK_URL)이 설정되어 있지 않습니다.",
                    "Choose a channel. No default channel (SLACK_WEBHOOK_URL in .env) is configured.",
                )
            )
        try:
            return tr("기본 채널", "Default channel"), validate_webhook(config.SLACK_WEBHOOK_URL)
        except ValueError as exc:
            raise ValueError(
                tr(
                    ".env의 SLACK_WEBHOOK_URL이 슬랙 웹훅 형식이 아닙니다.",
                    "SLACK_WEBHOOK_URL in .env is not a Slack webhook URL.",
                )
            ) from exc
    channel = db.get_slack_channel(channel_id)
    if not channel:
        raise LookupError(
            tr(
                "선택한 슬랙 채널이 없습니다. 목록을 새로고침하세요.",
                "That Slack channel no longer exists. Refresh the list.",
            )
        )
    return str(channel["name"]), validate_webhook(str(channel["webhook_url"]))


MAX_TEXT_CHARS = 3000


def escape_mrkdwn(text: str) -> str:
    """사용자가 쓴 글을 슬랙 특수 문법 없이 글자 그대로 보이게 바꿉니다.

    슬랙은 <!channel>, <!here>, <@U123> 같은 꺾쇠 문법으로 전체 알림·멘션을 보냅니다.
    &, <, > 를 슬랙 문서가 정한 방식(&amp; &lt; &gt;)으로 바꾸면 이런 문법이 동작하지 않습니다.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _send(webhook: str, text: str) -> None:
    try:
        response = httpx.post(
            webhook, json={"text": text}, timeout=20.0, follow_redirects=False
        )
    except httpx.HTTPError as exc:
        # httpx 예외 문구에는 요청 주소가 들어갈 수 있어 그대로 내보내지 않습니다.
        raise RuntimeError(
            tr(
                f"슬랙에 연결하지 못했습니다 ({type(exc).__name__}).",
                f"Could not reach Slack ({type(exc).__name__}).",
            )
        ) from None
    if response.status_code >= 400:
        hint = (
            tr(" 웹훅이 삭제되었거나 주소가 틀렸을 수 있습니다.", " The webhook may have been deleted or is wrong.")
            if response.status_code in (403, 404, 410)
            else ""
        )
        raise RuntimeError(
            tr(
                f"슬랙이 전송을 거부했습니다 ({response.status_code}).{hint}",
                f"Slack rejected the message ({response.status_code}).{hint}",
            )
        )


def post_text(text: str, channel_id: int | None = None) -> dict[str, Any]:
    """사용자가 쓴 글 한 덩어리를 고른 채널로 보냅니다. 회의 내용과 무관한 메시지용."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError(tr("보낼 메시지를 입력하세요.", "Enter a message to send."))
    if len(cleaned) > MAX_TEXT_CHARS:
        raise ValueError(
            tr(
                f"메시지가 너무 깁니다 ({MAX_TEXT_CHARS}자 이하).",
                f"The message is too long (max {MAX_TEXT_CHARS} characters).",
            )
        )
    channel_name, webhook = _resolve(channel_id)
    _send(webhook, escape_mrkdwn(cleaned))
    return {"ok": True, "channel": channel_name, "text": cleaned}


def post_meeting(meeting_id: int, channel_id: int | None = None) -> dict[str, Any]:
    """회의 한 건을 고른 채널(없으면 .env 기본 채널)의 웹훅으로 보냅니다."""
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise ValueError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    channel_name, webhook = _resolve(channel_id)
    _send(webhook, format_meeting_message(meeting))
    return {
        "ok": True,
        "meeting_id": meeting_id,
        "title": meeting.get("title") or "",
        "channel": channel_name,
    }
