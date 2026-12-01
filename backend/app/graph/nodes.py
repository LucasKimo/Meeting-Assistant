"""LangGraph 노드 네 개: summarize → decisions → actions → quality.

노드는 "상태를 받아, 바꿀 칸만 dict로 돌려주는 함수"입니다.
전체 MeetingState를 다시 조립하지 않습니다. 합치기는 workflow.py의 그래프가 합니다.

요약·결정·액션은 LLM(기본: 로컬 Ollama, shared/llm.py)으로 만듭니다.
모델에게 "JSON만 답하라"고 시키고, 그 JSON을 파싱해 상태 칸에 넣습니다.
마크다운 코드펜스(```json)로 감싸는 경우가 있어 _llm_json이 껍질을 벗깁니다.

quality는 LLM을 부르지 않습니다.
요약이 있으면 0.4, 결정이 있으면 0.3, 할 일이 있으면 0.3을 더해
"분석이 비어 있지 않은가"를 대략 점수화합니다. 사람 채점과 같은 정확도는 아닙니다.
"""

from __future__ import annotations

import json
import re
from typing import Any

from shared import llm
from shared.i18n import is_en, tr

from backend.app.graph.state import MeetingState


def _join_transcript(utterances: list[dict[str, Any]]) -> str:
    lines = []
    for u in utterances:
        lines.append(f"{u.get('speaker', 'Speaker')}: {u.get('text', '')}")
    return "\n".join(lines)


def _llm_json(prompt: str) -> dict[str, Any]:
    content = llm.chat(
        [
            {
                "role": "system",
                "content": "You are a meeting analyst. Reply with valid JSON only.",
            },
            {"role": "user", "content": prompt},
        ],
        json_mode=True,
    )
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
    return json.loads(content)


def _language_rule() -> str:
    """분석 결과(요약·결정·할 일)를 화면 언어로 쓰게 합니다. 화자 이름은 그대로 둡니다."""
    return (
        "Write every value in English. Keep speaker names as they are."
        if is_en()
        else "모든 값은 한국어로 작성하세요. 화자 이름은 그대로 둡니다."
    )


def summarize_node(state: MeetingState) -> dict[str, Any]:
    """회의록 전체를 짧은 요약 한 덩어리로 바꿉니다. 빈 회의록이면 LLM을 부르지 않습니다."""
    utterances = state.get("transcript") or []
    title = state.get("title") or tr("회의", "Meeting")
    text = _join_transcript(utterances)

    if not text.strip():
        return {
            "summary": tr("회의록이 비어 있어 요약할 내용이 없습니다.", "The transcript is empty, so there is nothing to summarize."),
            "errors": ["empty_transcript"],
        }

    data = _llm_json(
        tr(
            f"회의 제목: {title}\n회의록:\n{text}\n\n"
            'JSON으로만 답하세요: {"headline": "...", "summary": "..."}\n' + HEADLINE_RULE_KO,
            f"Meeting title: {title}\nTranscript:\n{text}\n\n"
            'Reply with JSON only: {"headline": "...", "summary": "..."}\n' + HEADLINE_RULE_EN,
        )
        + "\n" + _language_rule()
    )
    summary = str(data.get("summary") or "").strip()
    if not summary:
        raise RuntimeError(tr("LLM 응답에 summary가 없습니다.", "The LLM answer has no summary."))
    return {"summary": summary, "headline": clean_headline(data.get("headline")), "errors": []}


HEADLINE_RULE_KO = (
    "headline은 회의 전체에서 가장 중요한 결과를 담은 짧은 한 문장입니다(40자 안팎, 최대 80자). "
    "요약의 첫 문장을 그대로 옮기지 말고 새로 쓰세요."
)
HEADLINE_RULE_EN = (
    "headline is one short sentence with the most important outcome of the whole meeting "
    "(about 12 words, at most 20). Do not copy the summary's first sentence; write it fresh."
)


def clean_headline(value: Any) -> str:
    """모델이 준 한 줄 요약을 한 줄로 정리합니다. 너무 길면 버립니다(화면에서 자르지 않도록)."""
    text = " ".join(str(value or "").split()).strip(" \"'")
    return text if 0 < len(text) <= 200 else ""


def make_headline(title: str, summary: str) -> str:
    """이미 있는 요약에서 한 줄 요약만 만듭니다(한 줄 요약이 없던 예전 회의용)."""
    data = _llm_json(
        tr(
            f"회의 제목: {title}\n회의 요약:\n{summary}\n\n"
            'JSON으로만 답하세요: {"headline": "..."}\n' + HEADLINE_RULE_KO,
            f"Meeting title: {title}\nMeeting summary:\n{summary}\n\n"
            'Reply with JSON only: {"headline": "..."}\n' + HEADLINE_RULE_EN,
        )
        + "\n" + _language_rule()
    )
    return clean_headline(data.get("headline"))


def decisions_node(state: MeetingState) -> dict[str, Any]:
    """'그렇게 하자'로 모인 문장만 리스트로 뽑습니다. 요약 칸은 건드리지 않습니다."""
    utterances = state.get("transcript") or []
    text = _join_transcript(utterances)
    if not text.strip():
        return {"decisions": [], "errors": []}

    data = _llm_json(
        tr(
            f"회의록:\n{text}\n\n"
            '결정사항만 JSON으로: {"decisions": ["..."]}',
            f"Transcript:\n{text}\n\n"
            'Only the decisions, as JSON: {"decisions": ["..."]}',
        )
        + "\n" + _language_rule()
    )
    decisions = [str(d) for d in (data.get("decisions") or [])]
    return {"decisions": decisions[:15], "errors": []}


def actions_node(state: MeetingState) -> dict[str, Any]:
    """누가 무엇을 할지. assignee / task / status 세 칸으로 모양을 고정합니다."""
    utterances = state.get("transcript") or []
    text = _join_transcript(utterances)
    if not text.strip():
        return {"action_items": [], "errors": []}

    data = _llm_json(
        tr(
            f"회의록:\n{text}\n\n"
            '액션아이템 JSON: {"action_items": '
            '[{"assignee":"...","task":"...","status":"open"}]}',
            f"Transcript:\n{text}\n\n"
            'Action items as JSON: {"action_items": '
            '[{"assignee":"...","task":"...","status":"open"}]}',
        )
        + "\n" + _language_rule()
    )
    items = data.get("action_items") or []
    normalized = []
    for item in items[:15]:
        if not isinstance(item, dict):
            continue
        normalized.append(
            {
                "assignee": str(item.get("assignee") or tr("미정", "Unassigned")),
                "task": str(item.get("task") or ""),
                "status": str(item.get("status") or "open"),
            }
        )
    return {
        "action_items": normalized,
        "errors": [],
    }


def track_tasks_node(state: MeetingState) -> dict[str, Any]:
    """정기 회의 회차일 때만: 이번 회의록과 같은 정기 회의의 기존 할 일을 비교합니다.

    모델 입력은 이 회차 회의록(발언마다 seq)과 후보 할 일 목록뿐입니다. 다른 정기 회의나
    과거 회의록 전체는 넣지 않습니다. 결과는 검증 전 원본이고, 저장은 task_tracking.apply()가 합니다.
    실패해도 요약·결정은 살리고, 이번 회차의 기존 변경 기록도 그대로 둡니다(task_tracking=None).
    """
    from backend.app import task_tracking

    ctx = state.get("tracking_context")
    utterances = state.get("transcript") or []
    if not ctx or not utterances:
        return {"task_tracking": None, "errors": []}
    prompt = (
        f"Recurring meeting: {ctx['series_name']} — session {ctx['session_no']}\n"
        f"Session start: {ctx['session_start']} ({ctx['session_weekday']}), time zone {ctx['timezone']}.\n\n"
        "Existing tracked tasks of THIS recurring meeting (the only valid task ids):\n"
        f"{task_tracking.format_candidates(ctx)}\n\n"
        "Transcript of THIS session. Each line starts with its seq number:\n"
        f"{task_tracking.format_transcript(utterances)}\n\n"
        "Find the tasks (action items) this session discusses and how they changed.\n"
        "Reply with JSON only:\n"
        '{"tasks": [{"match": "existing" | "new" | "ambiguous", "task_id": <id or null>, '
        '"candidate_ids": [<ids, only for ambiguous>], "title": "<short task name>", '
        '"decision": "agreed" | "proposed", "evidence_seqs": [<seq>], '
        '"changes": {"assignee": {"value": "<person>", "decision": "agreed" | "proposed", "evidence_seqs": [<seq>]}, '
        '"due": {"text": "<the exact date words as spoken>", "date": "YYYY-MM-DD" | null, '
        '"decision": "agreed" | "proposed", "evidence_seqs": [<seq>]}, '
        '"status": {"value": "done", "decision": "agreed" | "proposed", "evidence_seqs": [<seq>]}}}]}\n'
        "Rules:\n"
        "- List only tasks this transcript actually talks about. Never list an existing task that is not mentioned.\n"
        "- match=existing with that task_id when it is the same work, even if worded differently. "
        "match=new only when no existing task is that work. If two or more existing tasks could fit and you "
        "cannot tell which, use match=ambiguous with their ids in candidate_ids.\n"
        "- In changes include only fields this session sets or changes. For a new task give its initial "
        "assignee and due date if they were stated. Omit fields that were not discussed.\n"
        "- assignee.value is the person who will do the task, not necessarily the speaker.\n"
        "- decision=agreed only when it was confirmed or agreed (e.g. \"let's move it to Friday\", "
        "\"OK, I'll take it\"). A suggestion or question nobody confirmed (e.g. \"shall we move it to Friday?\") "
        "is decision=proposed.\n"
        "- due.text must be copied exactly from the transcript (e.g. \"this Friday\", \"12월 4일 금요일\"). "
        "Resolve due.date from the session date; use null if it cannot be pinned to one day.\n"
        "- status=done only when the task was said to be finished.\n"
        "- evidence_seqs: seq numbers of the utterances that state it, including the confirming reply. "
        "Use seq numbers only; do not quote.\n"
        + _language_rule()
        + " Exception: keep due.text exactly as spoken, in the original language."
    )
    try:
        data = _llm_json(prompt)
    except Exception as exc:  # noqa: BLE001
        return {"task_tracking": None, "errors": [f"task_tracking_failed: {str(exc)[:200]}"]}
    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        return {"task_tracking": None, "errors": ["task_tracking_bad_json"]}
    return {"task_tracking": tasks, "errors": []}


def quality_node(state: MeetingState) -> dict[str, Any]:
    """앞 노드가 채운 칸을 보고 0~1 점수를 만듭니다. 모델 호출은 없습니다."""
    score = 0.0
    if state.get("summary"):
        score += 0.4
    if state.get("decisions"):
        score += 0.3
    if state.get("action_items"):
        score += 0.3
    if state.get("errors"):
        score = max(0.0, score - 0.1 * min(3, len(state["errors"])))
    return {"accuracy_score": round(score, 2), "errors": []}
