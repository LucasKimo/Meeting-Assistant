"""Pydantic schemas shared across Backend / ASR / MCP / Web."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class MeetingCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    participants: list[str] = Field(default_factory=list)
    agenda: str = ""
    # 저장 화자(speaker_profiles.id). 이 회의의 매칭 후보로 연결됩니다.
    speaker_ids: list[int] = Field(default_factory=list)
    # 정기 회의(recurring_meetings.id). 주면 이 회의는 그 정기 회의의 새 회차가 됩니다.
    series_id: Optional[int] = None


class SeriesCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field("", max_length=500)


class ActionItemEdit(BaseModel):
    """Summary ▸ Edit에서 고친 할 일 한 줄. status는 화면이 원래 값을 그대로 돌려줍니다."""

    assignee: str = Field("", max_length=100)
    task: str = Field("", max_length=1000)
    due: Optional[str] = Field(None, max_length=50)
    status: Optional[str] = Field(None, max_length=30)


class MeetingUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    participants: Optional[list[str]] = Field(None, max_length=50)
    agenda: Optional[str] = Field(None, max_length=1000)
    status: Optional[str] = None
    # Summary ▸ Edit (직접 고치기). 빈 값/빈 목록으로 지울 수 있습니다.
    headline: Optional[str] = Field(None, max_length=300)
    summary: Optional[str] = Field(None, max_length=20000)
    decisions: Optional[list[str]] = Field(None, max_length=100)
    action_items: Optional[list[ActionItemEdit]] = Field(None, max_length=100)


class SpeakerRename(BaseModel):
    """{"Speaker 1": "김철수", ...}. 두 라벨을 같은 이름으로 바꾸면 한 사람으로 합쳐집니다."""

    renames: dict[str, str]


class Utterance(BaseModel):
    seq: int
    speaker: str
    text: str
    timestamp: Optional[str] = None
    start: Optional[float] = None
    end: Optional[float] = None


class TranscriptPayload(BaseModel):
    meeting_id: int
    utterances: list[Utterance]
    source: str = "manual"  # manual | asr


class AnalyzeRequest(BaseModel):
    meeting_id: int


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    meeting_id: Optional[int] = None
    session_id: str = "default"


class ChatMessageCreate(BaseModel):
    """웹 채팅이 직접 만든 메시지(슬래시 명령, /help, 슬랙 전송 결과)를 대화 기록에 남길 때 씁니다.

    role: "user"(사용자가 친 명령) 또는 "app"(앱의 응답). LLM 답변("assistant")은 /api/v1/chat이 남깁니다.
    """

    role: str = Field(..., pattern="^(user|app)$")
    content: str = Field(..., min_length=1, max_length=8000)


class HealthResponse(BaseModel):
    status: str
    service: str
    time: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class TranscribeResponse(BaseModel):
    utterances: list[Utterance]
    mode: str
    message: str = ""
    segment_count: int = 0


class SlackChannelCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    description: str = Field("", max_length=200)  # 선택. 목록에서 이름 옆에 보임
    webhook_url: str = Field(..., min_length=1, max_length=1000)  # Teams Workflows 주소는 길어서 넉넉히


class SlackChannelUpdate(BaseModel):
    """Settings ▸ Slack ▸ Edit: 이름과 설명만(웹훅 주소는 바꾸지 않음)."""
    name: str = Field(..., min_length=1, max_length=50)
    description: str = Field("", max_length=200)


class SlackSendRequest(BaseModel):
    channel_id: Optional[int] = None  # None이면 .env의 기본 채널


class EmailSendRequest(BaseModel):
    recipient_ids: list[int] = Field(default_factory=list, max_length=200)  # 주소록(Settings ▸ Email)에서 고른 것
    addresses: list[str] = Field(default_factory=list, max_length=200)  # 직접 적은 주소


class EmailRecipientCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    address: str = Field(..., min_length=1, max_length=254)


class SlackMessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=3000)
    channel_id: Optional[int] = None  # None이면 .env의 기본 채널
