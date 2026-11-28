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


class MeetingUpdate(BaseModel):
    title: Optional[str] = None
    participants: Optional[list[str]] = None
    agenda: Optional[str] = None
    status: Optional[str] = None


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
    webhook_url: str = Field(..., min_length=1, max_length=300)


class SlackSendRequest(BaseModel):
    channel_id: Optional[int] = None  # None이면 .env의 기본 채널


class SlackMessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=3000)
    channel_id: Optional[int] = None  # None이면 .env의 기본 채널
