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

웹에서 채널 등록 (여러 채널, 사람마다 따로)
---------------------------
Settings ▸ Slack에서 이름 + 웹훅 주소를 등록하면 SQLite slack_channels 표에 등록한 사람
(owner_id)과 함께 저장되고, 보낼 때 체크해서 고릅니다. 채널은 등록한 사람만 보고·보내고·지울 수
있습니다(관리자도 남의 채널은 못 봄). .env의 SLACK_WEBHOOK_URL은 사이트 관리자만 쓰는 "기본 채널"입니다.

보안 규칙
  - https://hooks.slack.com/services/... 형식만 받습니다. 서버가 아무 주소로나
    요청을 보내게 되는 것(SSRF)을 막기 위해서입니다. 리다이렉트도 따라가지 않습니다.
  - 웹훅 원문은 API 응답·오류 문구·로그에 넣지 않습니다. 화면에는 mask_webhook() 결과만 갑니다.
  - 로그인한 누구나 자기 채널을 등록·삭제합니다. 웹 등록·삭제를 아예 끄려면
    .env에 SLACK_WEB_CHANNELS=false (그때도 자기 채널로 보내기는 됩니다).

Teams 채널 (기본 꺼짐: .env TEAMS_ENABLED=true 일 때만)
----------
같은 목록(slack_channels 표, kind='teams')에 Teams Workflows 웹훅도 등록할 수 있습니다.
add_channel()이 주소 모양으로 종류를 정하고, 보낼 때 _resolve()가 고른 종류에 따라
슬랙 mrkdwn 또는 Teams 카드(backend/app/teams_export.py)로 보냅니다. 본문 내용은
build_meeting_message()가 한 번 만들고 두 형식이 같이 씁니다. 설정법은 teams_export.py 맨 위.

MCP 서버(mcp_server/server.py)에는 슬랙 도구가 없습니다.
Cursor용 조회/분석과, 사람 채널로 올리는 일이 나뉘어 있습니다.
같은 설정 설명은 MCP 서버 파일 맨 위 주석에도 있습니다.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from backend.app import teams_export
from shared import config, db
from shared.i18n import tr


def build_meeting_message(meeting: dict[str, Any]) -> dict[str, Any]:
    """슬랙·Teams 공통 본문. {"title", "agenda", "sections": [{"heading", "note", "lines"}]}.

    각 채널 모듈이 이 구조를 자기 형식으로 그립니다(슬랙 mrkdwn: format_meeting_message,
    Teams 카드: teams_export.meeting_card). 보낼 내용이 없으면 ValueError.
    """
    title = str(meeting.get("title") or tr("회의", "Meeting"))
    agenda = str(meeting.get("agenda") or "").strip()
    sections: list[dict[str, Any]] = []

    summary = str(meeting.get("summary") or "").strip()
    decisions = [str(item) for item in (meeting.get("decisions") or []) if str(item).strip()]
    actions = [item for item in (meeting.get("action_items") or []) if isinstance(item, dict)]
    transcript = list(meeting.get("transcript") or [])

    if summary:
        sections.append({"heading": tr("요약", "Summary"), "lines": [summary]})
    if decisions:
        sections.append({"heading": tr("결정", "Decisions"), "lines": [f"• {item}" for item in decisions]})
    if actions:
        action_lines = []
        for item in actions:
            who = str(item.get("assignee") or tr("미정", "Unassigned"))
            task = str(item.get("task") or "").strip()
            if task:
                action_lines.append(f"• {who}: {task}")
        sections.append({"heading": tr("액션", "Action items"), "lines": action_lines})
    change_section = _session_change_section(meeting)
    if change_section:
        sections.append(change_section)
    if not summary and not decisions and not actions:
        if not transcript:
            raise ValueError(
                tr(
                    "보낼 회의 내용이 없습니다. 회의를 진행하거나 회의록을 만든 뒤 보내세요.",
                    "This meeting has nothing to send yet. Hold the meeting or save a transcript first.",
                )
            )
        transcript_lines = []
        for utterance in transcript[:40]:
            speaker = str(utterance.get("speaker") or "?")
            text = str(utterance.get("text") or "").strip()
            if text:
                transcript_lines.append(f"{speaker}: {text}")
        if len(transcript) > 40:
            transcript_lines.append(tr(f"… 외 {len(transcript) - 40}개", f"… and {len(transcript) - 40} more"))
        sections.append({"heading": tr("회의록", "Transcript"), "lines": transcript_lines})

    return {"title": title, "agenda": agenda, "sections": sections}


def format_meeting_message(meeting: dict[str, Any]) -> str:
    """슬랙 mrkdwn 글. *단어* 는 굵게."""
    message = build_meeting_message(meeting)
    lines = [f"*{message['title']}*"]
    if message["agenda"]:
        lines.append(f"{tr('안건', 'Agenda')}: {message['agenda']}")
    for section in message["sections"]:
        heading = f"*{section['heading']}*" + (f" {section['note']}" if section.get("note") else "")
        lines.extend(["", heading, *section["lines"]])
    return "\n".join(lines)[:3500]


def _fmt_value(field: str, value: Any) -> str:
    if value in (None, ""):
        return tr("없음", "none")
    if field == "status":
        return tr("완료", "done") if value == "done" else tr("진행 중", "open")
    return str(value)


def _session_change_section(meeting: dict[str, Any]) -> dict[str, Any] | None:
    """정기 회의 회차면 '이번 회차의 변경 사항'(확정된 것만) 구역을 만듭니다. 확인 필요 항목은 넣지 않습니다."""
    if not meeting.get("series_id") or meeting.get("id") is None:
        return None
    view = db.session_task_changes(int(meeting["id"]))
    if not view or not view.get("series") or not view.get("tracked"):
        return None
    info = view["series"]
    heading = tr("이번 회차의 변경 사항", "Changes in this session")
    note = tr(f"({info['name']} {info['session_no']}회차)", f"({info['name']}, session {info['session_no']})")
    names = {"assignee": tr("담당자", "Owner"), "due": tr("기한", "Due"), "status": tr("상태", "Status")}
    created: dict[int, dict[str, Any]] = {}
    lines: list[str] = []
    for c in view["changes"]:
        if c["kind"] == "created":
            entry = created.setdefault(c["task_id"], {"title": c["task_title"], "fields": {}})
            entry["fields"][c["field"]] = c["new_value"]
            continue
        if c["field"] == "status" and c["new_value"] == "done":
            lines.append(f"• #{c['task_id']} {c['task_title']}: {tr('완료', 'done')}")
        else:
            lines.append(
                f"• #{c['task_id']} {c['task_title']}: {names[c['field']]} "
                f"{_fmt_value(c['field'], c['old_value'])} → {_fmt_value(c['field'], c['new_value'])}"
            )
    for task_id, entry in created.items():
        extra = [
            f"{names[f]} {_fmt_value(f, entry['fields'][f])}" for f in ("assignee", "due") if entry["fields"].get(f)
        ]
        lines.append(f"• #{task_id} {entry['title']}: {tr('새 할 일', 'new task')}" + (f" ({', '.join(extra)})" if extra else ""))
    if not lines:
        lines.append(tr("변경 사항 없음", "No changes"))
    reviews = len(view.get("reviews") or [])
    if reviews:
        lines.append(tr(f"(확인 필요 {reviews}건은 앱에서 확인하세요)", f"({reviews} item(s) need review in the app)"))
    return {"heading": heading, "note": note, "lines": lines}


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


def _kind(channel: dict[str, Any]) -> str:
    return "teams" if channel.get("kind") == "teams" else "slack"


def _public(channel: dict[str, Any]) -> dict[str, Any]:
    """화면에 보낼 모양. webhook_url 원문은 넣지 않습니다."""
    kind = _kind(channel)
    masker = teams_export.mask_webhook if kind == "teams" else mask_webhook
    return {
        "id": channel["id"],
        "name": channel["name"],
        "description": channel.get("description") or "",
        "kind": kind,
        "masked": masker(channel["webhook_url"]),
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
        "description": "",
        "kind": "slack",
        "masked": mask_webhook(url),
        "created_at": None,
        "default": True,
    }


# 채널은 등록한 사람 것입니다. 아래 함수는 모두 owner_id(요청한 사람의 users.id)를 받아
# 그 사람의 채널만 보고·보내고·지웁니다. .env 기본 채널은 사이트 관리자(is_admin)만 씁니다.


def list_channels(owner_id: int, is_admin: bool) -> list[dict[str, Any]]:
    items = [
        _public(c) for c in db.list_slack_channels(owner_id) if config.TEAMS_ENABLED or _kind(c) != "teams"
    ]
    default = _default_channel() if is_admin else None
    return ([default] if default else []) + items


def update_channel(channel_id: int, owner_id: int, name: str, description: str = "") -> dict[str, Any] | None:
    """자기 채널의 이름·설명만 바꿉니다. 남의 채널이거나 없으면 None."""
    cleaned_name = name.strip().lstrip("#").strip()
    if not cleaned_name:
        raise ValueError(tr("채널 이름을 입력하세요.", "Enter a channel name."))
    cleaned_description = " ".join((description or "").split())[:200]
    updated = db.update_slack_channel(channel_id, owner_id, cleaned_name, cleaned_description)
    return _public(updated) if updated else None


def delete_channel(channel_id: int, owner_id: int) -> bool:
    """자기 채널만 지웁니다. 남의 채널이면 없는 것과 같이 False."""
    return db.delete_slack_channel(channel_id, owner_id)


def add_channel(name: str, webhook_url: str, owner_id: int, description: str = "") -> dict[str, Any]:
    cleaned_name = name.strip().lstrip("#").strip()
    cleaned_description = " ".join((description or "").split())[:200]
    if not cleaned_name:
        raise ValueError(tr("채널 이름을 입력하세요.", "Enter a channel name."))
    cleaned_url = (webhook_url or "").strip()
    if _WEBHOOK_RE.fullmatch(cleaned_url):
        kind = "slack"
    elif config.TEAMS_ENABLED and teams_export.is_webhook(cleaned_url):
        kind = "teams"
    elif not config.TEAMS_ENABLED:
        raise ValueError(
            tr(
                "슬랙 Incoming Webhook 주소가 아닙니다. "
                "https://hooks.slack.com/services/... 형식의 주소를 넣으세요.",
                "That is not a Slack Incoming Webhook URL. "
                "Use an address like https://hooks.slack.com/services/...",
            )
        )
    else:
        raise ValueError(
            tr(
                "Slack Incoming Webhook 또는 Teams Workflows 웹훅 주소가 아닙니다. "
                "https://hooks.slack.com/services/... 또는 Teams Workflows에서 복사한 주소를 넣으세요.",
                "That is not a Slack Incoming Webhook or Teams Workflows webhook URL. "
                "Use https://hooks.slack.com/services/... or the URL copied from Teams Workflows.",
            )
        )
    return _public(db.add_slack_channel(cleaned_name, cleaned_url, owner_id, kind, cleaned_description))


def _resolve(channel_id: int | None, owner_id: int, is_admin: bool) -> tuple[str, str, str]:
    """(채널 이름, 웹훅 주소, 종류 'slack'|'teams'). 없거나 남의 채널이면 LookupError,
    설정이 비거나 틀리면 ValueError. channel_id None = .env 기본 채널(관리자만)."""
    if channel_id is None:
        if not is_admin:
            raise ValueError(tr("보낼 채널을 고르세요.", "Choose a channel."))
        if not config.SLACK_WEBHOOK_URL:
            raise ValueError(
                tr(
                    "보낼 채널을 고르세요. 기본 채널(.env의 SLACK_WEBHOOK_URL)이 설정되어 있지 않습니다.",
                    "Choose a channel. No default channel (SLACK_WEBHOOK_URL in .env) is configured.",
                )
            )
        try:
            return tr("기본 채널", "Default channel"), validate_webhook(config.SLACK_WEBHOOK_URL), "slack"
        except ValueError as exc:
            raise ValueError(
                tr(
                    ".env의 SLACK_WEBHOOK_URL이 슬랙 웹훅 형식이 아닙니다.",
                    "SLACK_WEBHOOK_URL in .env is not a Slack webhook URL.",
                )
            ) from exc
    channel = db.get_slack_channel(channel_id, owner_id)
    if not channel:
        raise LookupError(
            tr(
                "선택한 채널이 없습니다. 목록을 새로고침하세요.",
                "That channel no longer exists. Refresh the list.",
            )
        )
    if _kind(channel) == "teams":
        if not config.TEAMS_ENABLED:
            raise LookupError(
                tr(
                    "Teams 채널은 꺼져 있습니다 (TEAMS_ENABLED=false).",
                    "Teams channels are turned off (TEAMS_ENABLED=false).",
                )
            )
        return str(channel["name"]), teams_export.validate_webhook(str(channel["webhook_url"])), "teams"
    return str(channel["name"]), validate_webhook(str(channel["webhook_url"])), "slack"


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


def post_text(text: str, channel_id: int | None = None, *, owner_id: int, is_admin: bool) -> dict[str, Any]:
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
    channel_name, webhook, kind = _resolve(channel_id, owner_id, is_admin)
    if kind == "teams":
        teams_export.send(webhook, teams_export.text_card(cleaned))
    else:
        _send(webhook, escape_mrkdwn(cleaned))
    return {"ok": True, "channel": channel_name, "kind": kind, "text": cleaned}


def post_meeting(meeting_id: int, channel_id: int | None = None, *, owner_id: int, is_admin: bool) -> dict[str, Any]:
    """회의 한 건을 고른 채널(없으면 .env 기본 채널)의 웹훅으로 보냅니다. Teams 채널이면 카드로."""
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise ValueError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    channel_name, webhook, kind = _resolve(channel_id, owner_id, is_admin)
    if kind == "teams":
        teams_export.send(webhook, teams_export.meeting_card(build_meeting_message(meeting)))
    else:
        _send(webhook, format_meeting_message(meeting))
    return {
        "ok": True,
        "meeting_id": meeting_id,
        "title": meeting.get("title") or "",
        "channel": channel_name,
        "kind": kind,
    }
