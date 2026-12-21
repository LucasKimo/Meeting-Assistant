"""메일 보내기 (SMTP). 회원가입 인증 코드(auth.py)와 회의 메일(email_export.py)이 함께 씁니다.

설정 (.env, 비밀번호처럼 다룰 것) — shared/config.py
    SMTP_HOST=smtp.gmail.com
    SMTP_PORT=587                 # 587(STARTTLS) | 465(SSL)
    SMTP_SECURITY=starttls        # starttls | ssl | none
    SMTP_USER=meetcap.noreply@gmail.com   # 보내기용 Gmail 권장(가입자 모두에게 보낸 사람으로 보임)
    SMTP_PASSWORD=앱비밀번호16자리         # Gmail은 일반 비밀번호가 아니라 "앱 비밀번호"
    SMTP_FROM=Meetcap <meetcap.noreply@gmail.com>   # 비우면 "Meetcap <SMTP_USER>"

앱 비밀번호는 보내는 계정 하나에서 한 번만 만듭니다. 가입하는 사람은 아무 설정 없이 받은 코드만 입력합니다.
설정이 없으면 is_configured()가 False이고, 부르는 쪽(auth.py)이 코드를 서버 창에 출력합니다.

보안 규칙 (예전 email_export.py와 같음)
  - 받는 주소에 줄바꿈·쉼표·꺾쇠 같은 머리글 조작 문자가 있으면 보내지 않습니다(메일 머리글 주입 방지).
  - 오류 문구에 비밀번호나 서버 응답 원문을 넣지 않습니다.
"""

from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

from shared import config
from shared.i18n import tr

# 흔한 주소 모양만 받습니다. 공백·쉼표·꺾쇠·따옴표·줄바꿈이 들어갈 수 없습니다.
_ADDRESS_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$"
)


def _sender() -> str:
    if config.SMTP_FROM:
        return config.SMTP_FROM.strip()
    return formataddr(("Meetcap", config.SMTP_USER)) if config.SMTP_USER else ""


def is_configured() -> bool:
    return bool(config.SMTP_HOST and _sender())


def valid_address(address: str) -> bool:
    cleaned = (address or "").strip()
    return len(cleaned) <= 254 and bool(_ADDRESS_RE.fullmatch(cleaned))


def sender_address() -> str:
    """보내는 주소(화면 표시용). 설정이 없으면 빈 값. 비밀번호·로그인 아이디는 넣지 않습니다."""
    return parseaddr(_sender())[1] if is_configured() else ""


def send_mail(
    to: str | list[str],
    subject: str,
    text: str,
    html: str | None = None,
    reply_to: str | None = None,
) -> None:
    """메일 한 통. 받는 사람이 여럿이면 모두 To에 넣습니다. 실패하면 RuntimeError(문구에 비밀값 없음)."""
    if not is_configured():
        raise RuntimeError(tr("메일 서버가 설정되어 있지 않습니다.", "No mail server is configured."))
    recipients = [to] if isinstance(to, str) else list(to)
    if not recipients or not all(valid_address(a) for a in recipients):
        raise ValueError(tr("이메일 주소 형식이 아닙니다.", "Not an email address."))
    if reply_to is not None and not valid_address(reply_to):
        raise ValueError(tr("이메일 주소 형식이 아닙니다.", "Not an email address."))
    msg = EmailMessage()
    sender = _sender()
    name, addr = parseaddr(sender)
    msg["From"] = formataddr((name, addr)) if addr else sender
    msg["To"] = ", ".join(a.strip() for a in recipients)
    if reply_to:
        msg["Reply-To"] = reply_to.strip()
    msg["Subject"] = subject.replace("\r", " ").replace("\n", " ")
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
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
