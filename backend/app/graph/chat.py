"""회의 챗봇 LangGraph: retrieve → answer.

이론 — 검색 다음 생성
---------------------
모델에게 회의 원문 전부를 매번 넣으면 글자 한도와 비용이 커집니다.
그래서 두 칸으로 나눕니다.

1. retrieve
   질문에서 두 글자 이상인 단어를 뽑고, 저장된 회의 글(제목·안건·요약·결정·할 일·발화)에
   그 단어가 들어 있는 회의만 고릅니다.
   벡터 DB나 임베딩 검색은 쓰지 않습니다. 부분 문자열 겹침입니다.
   아무것도 안 겹치면 최근 쪽 회의 몇 개를 그래도 넣어, 빈 자료로 답하지 않게 합니다.
   회의를 고르지 않은 질문이면 전체 회의 한 줄 목록(_catalog)을 맨 앞에 붙여,
   "회의 목록 보여줘"처럼 단어가 안 겹치는 질문에도 모든 회의가 보이게 합니다.
   meeting_id가 있으면 그 회의만 봅니다.

2. answer
   고른 글을 "회의 자료"로 붙이고, LLM(기본: OpenAI, LLM_PROVIDER로 바꿈)에게
   "이 자료 안에 있는 내용으로만 한국어로 답하고, 없으면 모른다고 말하라"고 시킵니다.
   이렇게 근거 글을 먼저 모으고 그 안에서만 답하게 하는 흐름을
   RAG(Retrieval-Augmented Generation, 검색으로 보강한 생성)의 작은 형태라고 부릅니다.
   여기서 검색 엔진은 SQLite에 들어 있는 회의 텍스트입니다.

그래프 모양은 분석 그래프와 같고, 상태 타입만 ChatState로 다릅니다.
  START → retrieve → answer → END
대화 원문은 그래프 밖 run_chat()이 chat_messages 테이블에 세션별로 남깁니다.
"""

from __future__ import annotations

import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from shared import db, llm
from shared.i18n import tr


class ChatState(TypedDict, total=False):
    question: str
    meeting_id: int | None
    owner_id: int  # 묻는 사람(users.id). 그 사람의 회의만 자료로 씁니다.
    context: str
    sources: list[dict[str, Any]]
    answer: str
    engine: str


def _tokens(question: str) -> list[str]:
    parts = re.split(r"[\s,?!.]+", question.strip())
    stop = {"은", "는", "이", "가", "을", "를", "에", "의", "뭐", "무엇", "알려줘", "해줘"}
    return [p for p in parts if len(p) >= 2 and p not in stop]


def _meeting_text(meeting: dict[str, Any]) -> str:
    # 회의 번호(#id)는 넣지 않습니다. 넣으면 답에 "회의 #5"처럼 번호가 나옵니다.
    lines = [
        f"회의: {meeting.get('title', '')}",
        f"안건: {meeting.get('agenda') or ''}",
        f"요약: {meeting.get('summary') or ''}",
    ]
    for decision in meeting.get("decisions") or []:
        lines.append(f"결정: {decision}")
    for item in meeting.get("action_items") or []:
        lines.append(f"액션: {item.get('assignee', '')} - {item.get('task', '')}")
    for utterance in meeting.get("transcript") or []:
        lines.append(f"{utterance.get('speaker', '?')}: {utterance.get('text', '')}")
    return "\n".join(lines)


def _catalog(meetings: list[dict[str, Any]]) -> str:
    """저장된 회의 전체의 한 줄 목록. "회의 목록 보여줘"처럼 단어가 안 겹치는 질문에도 전부 보이게."""
    lines = [tr(f"[전체 회의 목록 — 모두 {len(meetings)}개, 최신순]", f"[All meetings — {len(meetings)} in total, newest first]")]
    for m in meetings:
        date = str(m.get("created_at") or "")[:10]
        state = tr("요약 완료", "Summarized") if m.get("status") == "analyzed" else tr("요약 전", "Not summarized yet")
        agenda = str(m.get("agenda") or "").strip()
        parts = [
            str(m.get("title") or "").strip() or tr("(제목 없음)", "(untitled)"),
            tr(f"날짜: {date}", f"date: {date}") if date else "",
            tr(f"안건: {agenda}", f"agenda: {agenda}") if agenda else "",
            tr(f"상태: {state}", f"status: {state}"),
        ]
        lines.append("- " + " · ".join(p for p in parts if p))
    return "\n".join(lines)


def retrieve_node(state: ChatState) -> dict[str, Any]:
    """질문과 겹치는 회의 글을 context로 모읍니다. 답 문장은 여기서 만들지 않습니다."""
    meeting_id = state.get("meeting_id")
    owner_id = int(state.get("owner_id") or 0)
    if meeting_id:
        # 남의 회의 id면 자료 없음(API가 먼저 404로 막지만, 그래프만 따로 불려도 새지 않게).
        meeting = db.get_meeting(int(meeting_id)) if db.owns_meeting(int(meeting_id), owner_id) else None
        meetings = [meeting] if meeting else []
    else:
        meetings = db.list_meetings(owner_id)

    tokens = _tokens(state.get("question") or "")
    sources: list[dict[str, Any]] = []
    chunks: list[str] = []

    for meeting in meetings:
        if not meeting:
            continue
        text = _meeting_text(meeting)
        matched = not tokens or any(token in text for token in tokens)
        if not matched:
            continue
        sources.append({"meeting_id": meeting["id"], "title": meeting["title"]})
        chunks.append(text[:2500])

    if not chunks and meetings:
        for meeting in meetings[:3]:
            sources.append({"meeting_id": meeting["id"], "title": meeting["title"]})
            chunks.append(_meeting_text(meeting)[:1500])

    # 특정 회의를 고르지 않은 질문이면 전체 목록을 맨 앞에 둡니다(자세한 자료는 일부만 들어가도
    # 목록은 빠지지 않게). 목록은 짧아서 글자 한도 안에 듭니다.
    if not meeting_id and meetings:
        chunks.insert(0, _catalog([m for m in meetings if m]))
    context = "\n\n".join(chunks)[:8000]
    return {"context": context, "sources": sources[:8]}


def _llm_answer(question: str, context: str) -> str:
    material = context.strip() or tr("(저장된 회의 자료 없음)", "(no saved meeting material)")
    return llm.chat(
        [
            {
                "role": "system",
                "content": tr(
                    "당신은 회의 어시스턴트입니다. 주어진 회의 자료 안에서만 한국어로 답하세요. "
                    "자료에 없으면 모른다고 말하세요. 회의는 번호(#5 등) 없이 제목으로만 부르세요. "
                    "회의 목록을 물으면 [전체 회의 목록]에 있는 회의를 빠짐없이, 최신순으로, 아래 형식으로 보여 주세요:\n"
                    "1. 회의 제목\n    - 안건: …\n    - 상태: …\n2. 다음 회의 제목\n    - 안건: …\n    - 상태: …\n"
                    "상태는 목록에 적힌 값(요약 완료 / 요약 전)을 그대로 쓰세요.",
                    "You are a meeting assistant. Answer in English, using only the meeting material given. "
                    "If the material does not contain the answer, say you don't know. "
                    "Refer to meetings by title only, never by number (like #5). "
                    "When asked for the list of meetings, show every meeting in [All meetings], newest first, in this format:\n"
                    "1. Meeting title\n    - Agenda: …\n    - Status: …\n2. Next meeting title\n    - Agenda: …\n    - Status: …\n"
                    "Use the status exactly as listed (Summarized / Not summarized yet). "
                    "The material may be in Korean; answer in English anyway.",
                ),
            },
            {
                "role": "user",
                "content": tr(
                    f"질문: {question}\n\n회의 자료:\n{material}",
                    f"Question: {question}\n\nMeeting material:\n{material}",
                ),
            },
        ],
    )


def answer_node(state: ChatState) -> dict[str, Any]:
    """retrieve가 넣어 둔 context 안에서만 답합니다. LLM에 닿지 못하면 여기서 예외가 납니다."""
    question = state.get("question") or ""
    context = state.get("context") or ""
    return {
        "answer": _llm_answer(question, context),
        "engine": "langgraph-chat-llm",
    }


def build_chat_graph():
    graph = StateGraph(ChatState)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("answer", answer_node)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "answer")
    graph.add_edge("answer", END)
    return graph.compile()


_CHAT_APP = None


def get_chat_graph():
    global _CHAT_APP
    if _CHAT_APP is None:
        _CHAT_APP = build_chat_graph()
    return _CHAT_APP


def run_chat(
    *,
    question: str,
    meeting_id: int | None = None,
    session_id: str = "default",
    owner_id: int,
) -> dict[str, Any]:
    """Answer from the asking user's stored meetings. The reply always comes from the configured LLM."""
    db.init_db()
    db.add_chat_message(session_id, "user", question, meeting_id=meeting_id, owner_id=owner_id)
    final = get_chat_graph().invoke(
        {
            "question": question,
            "meeting_id": meeting_id,
            "owner_id": owner_id,
            "context": "",
            "sources": [],
            "answer": "",
            "engine": "",
        }
    )
    answer = final.get("answer") or ""
    sources = final.get("sources") or []
    db.add_chat_message(
        session_id,
        "assistant",
        answer,
        meeting_id=meeting_id,
        sources=sources,
        owner_id=owner_id,
    )
    return {
        "session_id": session_id,
        "question": question,
        "answer": answer,
        "sources": sources,
        "engine": final.get("engine") or "langgraph-chat-llm",
        "history": db.list_chat_messages(session_id, owner_id),
    }
