"""회의 요약을 이메일로 보냅니다 (Summary ▸ Send by Email). 전송은 backend/app/mailer.py(SMTP)가 합니다.

흐름
----
1. Settings ▸ Email에서 이름 + 주소를 저장합니다(표 email_recipients, 계정마다 따로).
2. Summary에서 주소록을 체크하거나 주소를 직접 적고 보냅니다.
   POST /api/v1/meetings/{id}/email {recipient_ids, addresses} → send_meeting()
3. 받는 사람을 모두 To에 넣은 메일 한 통을 보냅니다(회의 참석자끼리 서로 보이는 팀 메일 용도).

보내는 주소와 답장
------------------
보내는 주소(From)는 .env의 SMTP 계정 하나(가입 인증 메일과 같은 앱 공용 주소)입니다.
Reply-To는 보낸 사람 계정의 이메일(users.email)이라 답장은 그 사람에게 갑니다(옛 계정처럼 이메일이
없으면 Reply-To 없음). 본문 끝에 "OOO님이 보냄"을 적어 누가 보냈는지 보이게 합니다.

본문
----
슬랙·Teams와 같은 내용: slack_export.build_meeting_message()의 제목·안건·구역(요약, 결정, 할 일,
정기 회의 변경 사항, 요약이 없으면 회의록 앞부분)을 텍스트 본문과 HTML 본문으로 그립니다.

보안 규칙
---------
  - 주소는 mailer.valid_address()로만 받습니다(줄바꿈·쉼표·꺾쇠 → 메일 머리글 주입 방지).
  - 한 통에 EMAIL_MAX_RECIPIENTS(기본 20)명까지, 계정당 시간당 EMAIL_SENDS_PER_HOUR(기본 20)통까지.
    앱 공용 메일 계정이 아무 주소에나 보내는 스팸 창구가 되지 않게 하려는 것입니다.
  - HTML 본문의 모든 글자는 html.escape를 거칩니다(회의 내용에 태그가 있어도 그대로 글자로 보임).
"""

from __future__ import annotations

import html
import time
from typing import Any, Optional

from backend.app import mailer
from backend.app.slack_export import build_meeting_message
from shared import auth_store, config, db
from shared.i18n import tr


class NotConfigured(ValueError):
    """SMTP 설정이 없을 때 (API는 400)."""


class RateLimited(RuntimeError):
    """계정당 시간당 한도를 넘었을 때 (API는 429)."""


def status() -> dict[str, Any]:
    """화면에 보여 줄 메일 설정 상태. 비밀번호와 SMTP 로그인 아이디는 넣지 않습니다."""
    return {"configured": mailer.is_configured(), "sender": mailer.sender_address()}


def _clean_address(address: str) -> str:
    cleaned = (address or "").strip().lower()
    if not mailer.valid_address(cleaned):
        raise ValueError(tr(f"이메일 주소 형식이 아닙니다: {cleaned[:80]}", f"Not an email address: {cleaned[:80]}"))
    return cleaned


# ── 주소록 (Settings ▸ Email) ────────────────────────────────


def _clean_name(name: str) -> str:
    clean_name = " ".join((name or "").split())[:50]
    if not clean_name:
        raise ValueError(tr("이름을 입력하세요.", "Enter a name."))
    return clean_name


def add_recipient(owner_id: int, name: str, address: str) -> dict[str, Any]:
    return db.add_email_recipient(owner_id, _clean_name(name), _clean_address(address))


def update_recipient(owner_id: int, recipient_id: int, name: str, address: str) -> Optional[dict[str, Any]]:
    """남의 것이거나 없으면 None(→ 404). 검사는 추가할 때와 같습니다."""
    return db.update_email_recipient(recipient_id, owner_id, _clean_name(name), _clean_address(address))


# ── 메일 본문 ────────────────────────────────────────────────


def format_meeting_email(meeting: dict[str, Any], sender_name: str) -> tuple[str, str, str]:
    """(제목, 텍스트 본문, HTML 본문). 보낼 내용이 없으면 ValueError(build_meeting_message가 던짐)."""
    message = build_meeting_message(meeting)
    title = message["title"]
    date = str(meeting.get("created_at") or "")[:10]
    subject = tr(f"[회의록] {title}", f"Meeting notes: {title}") + (f" ({date})" if date else "")
    subject = " ".join(subject.split())  # 머리글에 줄바꿈이 들어가지 않게

    series = meeting.get("series")
    session = (
        tr(f"{series['name']} {series['session_no']}회차", f"{series['name']}, session {series['session_no']}")
        if series
        else ""
    )
    meta = " · ".join(p for p in (date, session) if p)
    participants = ", ".join(str(p) for p in (meeting.get("participants") or []) if str(p).strip())
    headline = str(meeting.get("headline") or "").strip()
    footer = tr(f"{sender_name}님이 Meetcap에서 보냄", f"Sent by {sender_name} via Meetcap")

    # 텍스트 본문 (HTML을 못 보는 메일 프로그램용)
    text_lines = [title]
    if meta:
        text_lines.append(meta)
    if participants:
        text_lines.append(f"{tr('참가자', 'Participants')}: {participants}")
    if message["agenda"]:
        text_lines.append(f"{tr('안건', 'Agenda')}: {message['agenda']}")
    if headline:
        text_lines.extend(["", headline])
    for section in message["sections"]:
        heading = section["heading"] + (f" {section['note']}" if section.get("note") else "")
        text_lines.extend(["", heading, "-" * len(heading), *section["lines"]])
    text_lines.extend(["", f"— {footer}"])
    text = "\n".join(text_lines)

    # HTML 본문 (메일 프로그램은 <style>을 무시하는 경우가 많아 인라인 스타일만 씀)
    esc = html.escape
    muted = "color:#5e5d59"
    parts = [
        '<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:15px;line-height:1.6;'
        'color:#1a1a19;max-width:680px">',
        f'<h1 style="font-size:22px;font-weight:600;margin:0 0 4px">{esc(title)}</h1>',
    ]
    if meta:
        parts.append(f'<p style="margin:0;{muted}">{esc(meta)}</p>')
    if participants:
        parts.append(f'<p style="margin:0;{muted}">{esc(tr("참가자", "Participants"))}: {esc(participants)}</p>')
    if message["agenda"]:
        parts.append(f'<p style="margin:0;{muted}">{esc(tr("안건", "Agenda"))}: {esc(message["agenda"])}</p>')
    if headline:
        parts.append(f'<p style="margin:16px 0 0;font-size:17px;font-weight:500">{esc(headline)}</p>')
    for section in message["sections"]:
        note = f' <span style="font-weight:400;{muted}">{esc(section["note"])}</span>' if section.get("note") else ""
        parts.append(f'<h2 style="font-size:16px;font-weight:600;margin:22px 0 6px">{esc(section["heading"])}{note}</h2>')
        lines = [str(line) for line in section["lines"] if str(line).strip()]
        bullets = [line[2:] for line in lines if line.startswith("• ")]
        if lines and len(bullets) == len(lines):
            parts.append('<ul style="margin:0;padding-left:20px">' + "".join(f"<li>{esc(b)}</li>" for b in bullets) + "</ul>")
        else:
            # 요약처럼 여러 줄인 글은 줄마다 문단으로
            for line in lines:
                for para in line.splitlines():
                    if para.strip():
                        parts.append(f'<p style="margin:0 0 6px">{esc(para)}</p>')
    parts.append(f'<p style="margin:28px 0 0;color:#8f8e89;font-size:13px">{esc(footer)}</p></div>')
    return subject, text, "".join(parts)


# ── 보내기 ───────────────────────────────────────────────────


def _resolve_recipients(owner_id: int, recipient_ids: list[int], addresses: list[str]) -> list[str]:
    saved = {r["id"]: r for r in db.list_email_recipients(owner_id)}
    found: list[str] = []
    for rid in recipient_ids:
        if rid not in saved:  # 지워졌거나 남의 주소 id
            raise LookupError(
                tr("선택한 받는 사람이 없습니다. 목록을 새로고침하세요.", "A chosen recipient no longer exists. Refresh the list.")
            )
        found.append(saved[rid]["address"].lower())
    found.extend(_clean_address(a) for a in addresses if a.strip())
    unique = list(dict.fromkeys(found))  # 같은 주소는 한 번만, 순서 유지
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


def _check_rate(owner_id: int, now: int) -> None:
    recent = db.email_sends_since(owner_id, now - 3600)
    if len(recent) >= config.EMAIL_SENDS_PER_HOUR:
        wait_min = max(1, (recent[0] + 3600 - now + 59) // 60)
        raise RateLimited(
            tr(
                f"한 시간에 {config.EMAIL_SENDS_PER_HOUR}통까지 보낼 수 있습니다. {wait_min}분 뒤에 다시 하세요.",
                f"You can send {config.EMAIL_SENDS_PER_HOUR} emails per hour. Try again in {wait_min} min.",
            )
        )


def send_meeting(meeting_id: int, owner_id: int, recipient_ids: list[int], addresses: list[str]) -> dict[str, Any]:
    """회의 한 건을 메일 한 통으로. 회의 주인 확인은 main.py의 _guard_ids가 먼저 합니다."""
    if not mailer.is_configured():
        raise NotConfigured(
            tr(
                "메일 서버가 설정되지 않았습니다. .env에 SMTP_HOST와 SMTP_USER(또는 SMTP_FROM)를 넣고 Backend를 다시 시작하세요.",
                "No mail server is set up. Put SMTP_HOST and SMTP_USER (or SMTP_FROM) in .env and restart the backend.",
            )
        )
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise LookupError(tr("회의를 찾을 수 없습니다.", "Meeting not found."))
    to = _resolve_recipients(owner_id, recipient_ids, addresses)
    now = int(time.time())
    _check_rate(owner_id, now)

    with db.connect() as conn:
        user = auth_store.get_user(conn, owner_id) if owner_id else None
    sender_name = (user["display_name"] or user["username"]) if user else "Meetcap"
    reply_to = (user["email"] or "").strip() if user is not None and "email" in user.keys() else ""
    if reply_to and not mailer.valid_address(reply_to):
        reply_to = ""

    meeting["series"] = db.session_info(meeting)
    subject, text, body_html = format_meeting_email(meeting, sender_name)
    mailer.send_mail(to, subject, text, body_html, reply_to=reply_to or None)
    db.record_email_send(owner_id, meeting_id, len(to), now)
    return {"ok": True, "meeting_id": meeting_id, "title": meeting.get("title") or "", "to": to}
