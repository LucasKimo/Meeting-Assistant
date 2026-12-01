"""저장된 회의를 이메일로 보냅니다. 전송 수단은 SMTP입니다(Gmail·Outlook·회사 메일 서버 모두 같은 방식).

설정 (.env, 비밀번호처럼 다룰 것)
---------------------------------
    SMTP_HOST=smtp.gmail.com        # 메일 서버
    SMTP_PORT=587                   # 587(STARTTLS) | 465(SSL) | 25
    SMTP_SECURITY=starttls          # starttls | ssl | none
    SMTP_USER=you@example.com       # 로그인 아이디 (없으면 로그인 없이 보냄)
    SMTP_PASSWORD=앱_비밀번호        # Gmail은 일반 비밀번호가 아니라 "앱 비밀번호"
    SMTP_FROM=Meeting Recap <you@example.com>   # 비우면 SMTP_USER

비밀번호는 .env에만 둡니다. 웹 화면에서는 바꿀 수 없고, API 응답·오류 문구에도 넣지 않습니다.

받는 사람
---------
Settings ▸ Email에서 이름 + 주소를 저장해 두고(표 email_recipients), Summary 화면에서 골라 보냅니다.
저장하지 않은 주소도 보낼 때 직접 적을 수 있습니다. 한 번에 보내는 메일 한 통에 받는 사람을 모두 To로 넣습니다
(회의 참석자끼리 서로 보이는 팀 메일 용도). 로그인이 없으므로 인터넷에 공개할 때는 EMAIL_WEB_RECIPIENTS=false로
받는 사람 등록·삭제를 끄세요.

보안 규칙
  - 주소에 줄바꿈·쉼표·꺾쇠 같은 머리글 조작 문자가 있으면 받지 않습니다(메일 머리글 주입 방지).
  - 한 번에 받는 사람은 EMAIL_MAX_RECIPIENTS(기본 20)명까지.
"""

from __future__ import annotations

import html
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Any

from shared import config, db
from shared.i18n import tr

# 흔한 주소 모양만 받습니다. 공백·쉼표·꺾쇠·따옴표·줄바꿈이 들어갈 수 없습니다.
_ADDRESS_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$")


class NotConfigured(ValueError):
    """SMTP 설정이 없을 때 (API는 400)."""


def validate_address(address: str) -> str:
    cleaned = (address or "").strip()
    if len(cleaned) > 254 or not _ADDRESS_RE.fullmatch(cleaned):
        raise ValueError(
            tr(f"이메일 주소 형식이 아닙니다: {cleaned[:80]}", f"Not an email address: {cleaned[:80]}")
        )
    return cleaned


def _sender() -> str:
    return (config.SMTP_FROM or config.SMTP_USER).strip()


def is_configured() -> bool:
    return bool(config.SMTP_HOST and _sender())


def status() -> dict[str, Any]:
    """화면에 보여 줄 SMTP 상태. 비밀번호와 로그인 아이디는 넣지 않습니다."""
    return {
        "configured": is_configured(),
        "sender": _sender() if is_configured() else "",
        "host": config.SMTP_HOST if is_configured() else "",
    }


# ── 받는 사람 (Settings ▸ Email) ─────────────────────────────


def list_recipients() -> list[dict[str, Any]]:
    return db.list_email_recipients()


def add_recipient(name: str, address: str) -> dict[str, Any]:
    clean_name = " ".join((name or "").split())[:50]
    return db.add_email_recipient(clean_name, validate_address(address).lower())


# ── 메일 본문 ────────────────────────────────────────────────


def _sections(meeting: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """(제목, 줄들) 목록. 텍스트 본문과 HTML 본문이 같이 씁니다."""
    from backend.app.slack_export import _session_change_lines

    out: list[tuple[str, list[str]]] = []
    headline = str(meeting.get("headline") or "").strip()
    summary = str(meeting.get("summary") or "").strip()
    decisions = [str(d).strip() for d in (meeting.get("decisions") or []) if str(d).strip()]
    actions = [a for a in (meeting.get("action_items") or []) if isinstance(a, dict) and str(a.get("task") or "").strip()]
    if headline:
        out.append(("", [headline]))
    if summary:
        out.append((tr("요약", "Summary"), summary.splitlines()))
    if decisions:
        out.append((tr("결정 사항", "Decisions"), [f"• {d}" for d in decisions]))
    if actions:
        out.append(
            (
                tr("할 일", "Action items"),
                [f"• {a.get('assignee') or tr('미정', 'Unassigned')}: {str(a.get('task')).strip()}" for a in actions],
            )
        )
    changes = _session_change_lines(meeting)
    if changes:
        out.append((changes[0].strip("*").split("*")[0].strip(), changes[1:]))
    if not out:
        transcript = list(meeting.get("transcript") or [])
        if not transcript:
            raise ValueError(
                tr(
                    "보낼 회의 내용이 없습니다. 회의를 진행하거나 회의록을 만든 뒤 보내세요.",
                    "This meeting has nothing to send yet. Hold the meeting or save a transcript first.",
                )
            )
        lines = [f"{u.get('speaker') or '?'}: {str(u.get('text') or '').strip()}" for u in transcript[:60]]
        if len(transcript) > 60:
            lines.append(tr(f"… 외 {len(transcript) - 60}개", f"… and {len(transcript) - 60} more"))
        out.append((tr("회의록", "Transcript"), lines))
    return out


def format_meeting_email(meeting: dict[str, Any]) -> tuple[str, str, str]:
    """(제목, 텍스트 본문, HTML 본문)."""
    title = str(meeting.get("title") or tr("회의", "Meeting"))
    date = str(meeting.get("created_at") or "")[:10]
    subject = tr(f"[회의록] {title}", f"Meeting notes: {title}") + (f" ({date})" if date else "")
    subject = " ".join(subject.split())  # 머리글에 줄바꿈이 들어가지 않게
    sections = _sections(meeting)

    meta = [p for p in (date, meeting.get("series") and meeting["series"].get("name")) if p]
    participants = ", ".join(meeting.get("participants") or [])
    text_lines = [title]
    if meta:
        text_lines.append(" · ".join(str(m) for m in meta))
    if participants:
        text_lines.append(f"{tr('참가자', 'Participants')}: {participants}")
    for head, lines in sections:
        text_lines.append("")
        if head:
            text_lines.extend([head, "-" * len(head)])
        text_lines.extend(lines)
    text_lines.extend(["", tr("— Meeting Recap에서 보냄", "— Sent from Meeting Recap")])
    text = "\n".join(text_lines)

    esc = html.escape
    parts = [
        '<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:15px;line-height:1.6;color:#1a1a19;max-width:680px">',
        f'<h1 style="font-size:22px;font-weight:600;margin:0 0 4px">{esc(title)}</h1>',
    ]
    if meta:
        parts.append(f'<p style="margin:0;color:#5e5d59">{esc(" · ".join(str(m) for m in meta))}</p>')
    if participants:
        parts.append(f'<p style="margin:0;color:#5e5d59">{esc(tr("참가자", "Participants"))}: {esc(participants)}</p>')
    for head, lines in sections:
        if not head:  # headline
            parts.append(f'<p style="margin:16px 0 0;font-size:17px;font-weight:500">{esc(lines[0])}</p>')
            continue
        parts.append(f'<h2 style="font-size:16px;font-weight:600;margin:22px 0 6px">{esc(head)}</h2>')
        bullets = [ln[2:] for ln in lines if ln.startswith("• ")]
        if bullets and len(bullets) == len(lines):
            parts.append('<ul style="margin:0;padding-left:20px">' + "".join(f"<li>{esc(b)}</li>" for b in bullets) + "</ul>")
        else:
            parts.append("".join(f'<p style="margin:0 0 6px">{esc(ln)}</p>' for ln in lines if ln.strip()))
    parts.append(f'<p style="margin:28px 0 0;color:#8f8e89;font-size:13px">{esc(tr("Meeting Recap에서 보냄", "Sent from Meeting Recap"))}</p></div>')
    return subject, text, "".join(parts)


# ── 보내기 ───────────────────────────────────────────────────


def _resolve_recipients(recipient_ids: list[int], addresses: list[str]) -> list[str]:
    found: list[str] = []
    saved = {r["id"]: r for r in db.list_email_recipients()}
    for rid in recipient_ids:
        if rid not in saved:
            raise LookupError(
                tr("선택한 받는 사람이 없습니다. 목록을 새로고침하세요.", "A chosen recipient no longer exists. Refresh the list.")
            )
        r = saved[rid]
        found.append(formataddr((r["name"], r["address"])) if r["name"] else r["address"])
    for a in addresses:
        if a.strip():
            found.append(validate_address(a).lower())
    # 같은 주소는 한 번만
    unique: list[str] = []
    seen: set[str] = set()
    for item in found:
        addr = parseaddr(item)[1].lower()
        if addr not in seen:
            seen.add(addr)
            unique.append(item)
    if not unique:
        raise ValueError(tr("받는 사람을 고르거나 주소를 적으세요.", "Choose a recipient or enter an address."))
    if len(unique) > config.EMAIL_MAX_RECIPIENTS:
        raise ValueError(
            tr(
                f"한 번에 {config.EMAIL_MAX_RECIPIENTS}명까지 보낼 수 있습니다.",
                f"You can send to at most {config.EMAIL_MAX_RECIPIENTS} people at once.",
            )
        )
    return unique


def _deliver(msg: EmailMessage) -> None:
    security = config.SMTP_SECURITY
    context = ssl.create_default_context()
    try:
        if security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=20, context=context)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20)
        with server:
            if security == "starttls":
                server.starttls(context=context)
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError(
            tr(
                "메일 서버 로그인에 실패했습니다. .env의 SMTP_USER / SMTP_PASSWORD를 확인하세요(Gmail은 앱 비밀번호).",
                "The mail server rejected the login. Check SMTP_USER / SMTP_PASSWORD in .env (Gmail needs an app password).",
            )
        ) from None
    except smtplib.SMTPRecipientsRefused:
        raise RuntimeError(tr("메일 서버가 받는 사람 주소를 거부했습니다.", "The mail server refused the recipient address.")) from None
    except (smtplib.SMTPException, OSError) as exc:
        # 예외 문구에 서버 응답이 섞일 수 있어 종류만 알립니다.
        raise RuntimeError(
            tr(
                f"메일을 보내지 못했습니다 ({type(exc).__name__}). .env의 SMTP 설정을 확인하세요.",
                f"Could not send the email ({type(exc).__name__}). Check the SMTP settings in .env.",
            )
        ) from None


def send_meeting(meeting_id: int, recipient_ids: list[int], addresses: list[str]) -> dict[str, Any]:
    if not is_configured():
        raise NotConfigured(
            tr(
                "메일 서버가 설정되지 않았습니다. .env에 SMTP_HOST와 SMTP_FROM(또는 SMTP_USER)을 넣고 Backend를 다시 시작하세요.",
                "No mail server is set up. Put SMTP_HOST and SMTP_FROM (or SMTP_USER) in .env and restart the backend.",
            )
        )
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise LookupError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    meeting["series"] = db.session_info(meeting)
    to = _resolve_recipients(recipient_ids, addresses)
    subject, text, body_html = format_meeting_email(meeting)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = _sender()
    msg["To"] = ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(body_html, subtype="html")
    _deliver(msg)
    return {"ok": True, "meeting_id": meeting_id, "title": meeting.get("title") or "", "to": [parseaddr(t)[1] for t in to]}
