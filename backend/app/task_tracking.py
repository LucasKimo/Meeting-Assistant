"""정기 회의 회차의 할 일 변경 감지: 후보 만들기 → 모델 → 검증 → 한 트랜잭션으로 반영.

흐름
----
1. build_context(): 이 회차의 정기 회의에 속한 할 일만 후보로 모읍니다.
   - 이 회차보다 앞선 회차에서 생긴 할 일 + (다시 분석할 때) 이 회차가 만든 할 일
   - 이 회차 이전에 이미 완료된 할 일은 뺍니다. 직전 회차에서 언급이 없던 오래된 미완료도 들어갑니다.
   - 각 후보의 값은 "이 회차 직전 시점" 값이고, 마지막 근거 발언 한 줄만 붙입니다.
     과거 회의록 전체는 넣지 않습니다. 다른 정기 회의의 할 일·회의록은 처음부터 읽지 않습니다.
2. 모델(graph/nodes.py track_tasks_node)은 이 회차 회의록(발언마다 seq 번호)과 후보를 받고,
   할 일마다 후보 id 또는 new/ambiguous, 바뀐 필드, 근거 seq 번호만 돌려줍니다. 인용문은 받지 않습니다.
3. validate(): 저장 전에 모든 항목을 검사합니다. 하나라도 걸리면 그 필드는 반영하지 않고
   '확인 필요'(task_reviews)로 남깁니다.
     - 후보 id가 이 정기 회의·이 회차 시점의 후보가 아님 → invalid_candidate
     - 근거 seq가 비었거나 이 회차 회의록에 없음 → no_evidence / evidence_outside_session
     - decision이 proposed, 또는 근거 발언이 모두 물음표로 끝남 → proposal / question
     - 담당자 이름이 근거 발언에 없고, 본인이 "제가 할게요"처럼 맡은 것도 아님 → not_supported
     - 기한 원문이 근거 발언에 없음 → not_supported, 날짜를 확정할 수 없음 → date_unresolved
     - 모델이 ambiguous → ambiguous, 새 할 일인데 기존 후보와 제목이 매우 비슷함 → similar_existing
4. apply(): 정기 회의마다 잠금(직렬 처리) + BEGIN IMMEDIATE 한 트랜잭션.
   이 회차가 전에 남긴 이력·확인 필요를 지우고 새로 넣은 뒤 현재값을 재계산합니다
   (shared/task_store.py recompute_task). 회의 종료를 두 번 눌러도, 재분석해도 이력은 한 벌입니다.
   현재값은 항상 '가장 늦은 회차의 기록'이라, 옛 회차를 다시 분석해도 최신 값이 되돌아가지 않습니다.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import threading
from datetime import date, datetime, timedelta
from typing import Any, Optional

from shared import db, task_store

TIMEZONE = "Asia/Seoul (KST, UTC+9)"

# ── 날짜 해석 ────────────────────────────────────────────────

_KO_WD = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}
_EN_WD = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
_EN_MONTH = {
    m: i + 1
    for i, names in enumerate(
        [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
         ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
         ("oct", "october"), ("nov", "november"), ("dec", "december")]
    )
    for m in names
}
_EN_MONTH_RE = "|".join(sorted(_EN_MONTH, key=len, reverse=True))
_EN_WD_RE = "|".join(sorted(_EN_WD, key=len, reverse=True))


def _weekday_in(text: str) -> Optional[int]:
    m = re.search(r"([월화수목금토일])\s*요일", text)
    if m:
        return _KO_WD[m.group(1)]
    m = re.search(r"\(([월화수목금토일])\)", text)
    if m:
        return _KO_WD[m.group(1)]
    m = re.search(rf"\b({_EN_WD_RE})\b", text)
    if m:
        return _EN_WD[m.group(1)]
    return None


def _infer_year(month: int, day: int, ref: date) -> Optional[date]:
    try:
        d = date(ref.year, month, day)
    except ValueError:
        return None
    if d < ref - timedelta(days=60):
        try:
            d = date(ref.year + 1, month, day)
        except ValueError:
            return None
    return d


def resolve_date(text: str, ref: date) -> Optional[date]:
    """'12월 4일 금요일', '이번 주 금요일', 'next Friday', '내일' 등을 회차 날짜 기준으로 풉니다.

    확정할 수 없으면 None. 명시 날짜와 요일이 맞지 않거나, 이미 지난 날이 나와도 None입니다.
    """
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not t:
        return None
    weekday = _weekday_in(t)
    explicit: Optional[date] = None
    m = re.search(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", t)
    if m:
        try:
            explicit = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if explicit is None:
        m = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", t) or re.search(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])", t)
        if m:
            explicit = _infer_year(int(m.group(1)), int(m.group(2)), ref)
            if explicit is None:
                return None
    if explicit is None:
        m = re.search(rf"\b({_EN_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", t)
        if m:
            explicit = _infer_year(_EN_MONTH[m.group(1)], int(m.group(2)), ref)
        else:
            m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_EN_MONTH_RE})\b", t)
            if m:
                explicit = _infer_year(_EN_MONTH[m.group(2)], int(m.group(1)), ref)
    if explicit is not None:
        if weekday is not None and explicit.weekday() != weekday:
            return None  # "12월 3일 금요일"처럼 서로 맞지 않으면 확정하지 않습니다
        return explicit if explicit >= ref else None

    if re.search(r"오늘|today", t):
        return ref
    if re.search(r"모레|day after tomorrow", t):
        return ref + timedelta(days=2)
    if re.search(r"내일|tomorrow", t):
        return ref + timedelta(days=1)
    if weekday is None:
        return None  # "이번 주 안에", "다음 달 초" 같은 표현은 날짜 하나로 정할 수 없습니다
    if re.search(r"다다음\s*주|week after next", t):
        offset: Optional[int] = 2
    elif re.search(r"다음\s*주|담주|차주|next", t):
        offset = 1
    elif re.search(r"이번\s*주|금주|this", t):
        offset = 0
    else:
        offset = None
    if offset is None:
        d = ref + timedelta(days=(weekday - ref.weekday()) % 7)
    else:
        d = ref - timedelta(days=ref.weekday()) + timedelta(days=7 * offset + weekday)
    return d if d >= ref else None


# ── 후보 (모델 입력) ─────────────────────────────────────────


def _parse_ts(value: Any) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _transcript_hash(transcript: list[dict[str, Any]]) -> str:
    raw = json.dumps([[u.get("seq"), u.get("speaker"), u.get("text")] for u in transcript], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _values_before(conn, task_id: int, meeting_id: int) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT field, new_value, meeting_id, evidence_seqs FROM task_changes "
        "WHERE task_id = ? AND meeting_id < ? ORDER BY meeting_id, id",
        (task_id, meeting_id),
    ).fetchall()
    values: dict[str, Any] = {f: None for f in task_store.FIELDS}
    last_evidence: Optional[tuple[int, list[int]]] = None
    for r in rows:
        values[r["field"]] = r["new_value"]
        seqs = task_store.loads(r["evidence_seqs"])
        if seqs:
            last_evidence = (r["meeting_id"], seqs)
    values["status"] = values["status"] or "open"
    values["_last_evidence"] = last_evidence
    return values


def build_context(meeting: dict[str, Any]) -> Optional[dict[str, Any]]:
    """회차면 모델에 줄 문맥(후보 할 일 + 회차 날짜), 일반 회의면 None."""
    info = db.session_info(meeting)
    if not info:
        return None
    meeting_id = int(meeting["id"])
    series_id = int(info["id"])
    transcript = list(meeting.get("transcript") or [])
    candidates = []
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tracked_tasks WHERE series_id = ? AND created_meeting_id <= ? ORDER BY id",
            (series_id, meeting_id),
        ).fetchall()
        for row in rows:
            own = row["created_meeting_id"] == meeting_id
            if own:
                # 이 회차를 다시 분석하는 경우: 지난번 결과로 만든 할 일도 후보로 줘서 같은 id를 다시 쓰게 합니다.
                values = {"assignee": row["assignee"], "due": row["due_date"], "status": "open", "_last_evidence": None}
            else:
                values = _values_before(conn, row["id"], meeting_id)
                if values["status"] == "done":
                    continue
            evidence_line = ""
            if values.get("_last_evidence"):
                ev_meeting, seqs = values["_last_evidence"]
                ev_m = db.get_meeting(ev_meeting)
                found = task_store.evidence_of((ev_m or {}).get("transcript") or [], seqs[-1:])
                if found:
                    evidence_line = f'{found[0]["speaker"]}: {found[0]["text"]}'[:200]
            candidates.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "assignee": values.get("assignee"),
                    "due": values.get("due"),
                    "status": values.get("status") or "open",
                    "last_evidence": evidence_line,
                    "from_this_session": own,
                }
            )
    stamps = [_parse_ts(u.get("timestamp")) for u in transcript]
    start = next((s for s in stamps if s), None) or _parse_ts(meeting.get("created_at")) or datetime.now()
    return {
        "meeting_id": meeting_id,
        "series_id": series_id,
        "series_name": info["name"],
        "session_no": info["session_no"],
        "session_start": start.strftime("%Y-%m-%d %H:%M"),
        "session_weekday": start.strftime("%A"),
        "timezone": TIMEZONE,
        "candidates": candidates,
        "participants": list(meeting.get("participants") or []),
        "transcript_hash": _transcript_hash(transcript),
    }


def format_candidates(ctx: dict[str, Any]) -> str:
    if not ctx["candidates"]:
        return "(none — this is the first time tasks are tracked; every confirmed task is new)"
    lines = []
    for c in ctx["candidates"]:
        parts = [
            f"id={c['id']}",
            f"title: {c['title']}",
            f"assignee: {c['assignee'] or '-'}",
            f"due: {c['due'] or '-'}",
            f"status: {c['status']}",
        ]
        if c["last_evidence"]:
            parts.append(f'last evidence: "{c["last_evidence"]}"')
        lines.append("- " + " | ".join(parts))
    return "\n".join(lines)


def format_transcript(transcript: list[dict[str, Any]]) -> str:
    lines = []
    for u in transcript:
        ts = str(u.get("timestamp") or "")[11:16]
        lines.append(f"[seq {u.get('seq')}]{' ' + ts if ts else ''} {u.get('speaker', '?')}: {u.get('text', '')}")
    return "\n".join(lines)


# ── 검증 ─────────────────────────────────────────────────────

_FIRST_PERSON = re.compile(r"제가|저는|저도|내가|나는|제 쪽|저희 쪽|\bi(?:'ll| will| can| am|'m)\b|\bme\b|\bmyself\b", re.I)


def _base(name: Any) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", str(name or "")).strip().lower()


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _title_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _seqs(value: Any) -> list[int]:
    out = []
    for v in value if isinstance(value, list) else [value]:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            continue
    return list(dict.fromkeys(out))


class _Checker:
    def __init__(self, ctx: dict[str, Any], transcript: list[dict[str, Any]], meeting: dict[str, Any]):
        self.ctx = ctx
        self.by_seq = {int(u["seq"]): u for u in transcript if u.get("seq") is not None}
        self.meeting = meeting
        self.participants = [_base(p) for p in ctx.get("participants") or []]

    def evidence(self, raw: Any) -> tuple[Optional[str], list[int]]:
        seqs = _seqs(raw)
        if not seqs:
            return "no_evidence", []
        if any(s not in self.by_seq for s in seqs):
            return "evidence_outside_session", [s for s in seqs if s in self.by_seq]
        return None, seqs

    def speaker(self, seqs: list[int]) -> Optional[str]:
        return self.by_seq[seqs[-1]].get("speaker") if seqs else None

    def texts(self, seqs: list[int]) -> list[str]:
        return [str(self.by_seq[s].get("text") or "") for s in seqs]

    def is_question_only(self, seqs: list[int]) -> bool:
        return all(t.rstrip().endswith(("?", "？")) for t in self.texts(seqs))

    def ref_date(self, seqs: list[int]) -> date:
        for s in seqs:
            ts = _parse_ts(self.by_seq[s].get("timestamp"))
            if ts:
                return ts.date()
        ts = _parse_ts(self.ctx["session_start"] + ":00")
        return ts.date() if ts else date.today()

    def assignee_supported(self, value: str, seqs: list[int]) -> bool:
        name = _base(value)
        if not name:
            return False
        tokens = {name, name.split(" ")[0]}
        for s in seqs:
            text = _norm(self.by_seq[s].get("text"))
            if any(tok and tok in text for tok in tokens):
                return True
            if _base(self.by_seq[s].get("speaker")) == name and _FIRST_PERSON.search(text):
                return True
        return False

    def assignee_value(self, value: str) -> str:
        """참가자 이름과 같으면 회의록에 쓰인 표기를 씁니다."""
        name = _base(value)
        for label in self.ctx.get("participants") or []:
            if _base(label) == name:
                return re.sub(r"\s*\([^)]*\)\s*$", "", label).strip()
        return str(value).strip()


def validate(ctx: dict[str, Any], meeting: dict[str, Any], raw_items: list[Any]) -> dict[str, Any]:
    """모델 결과를 반영할 항목(creates/updates)과 확인 필요(reviews)로 나눕니다. DB는 건드리지 않습니다."""
    check = _Checker(ctx, list(meeting.get("transcript") or []), meeting)
    candidates = {c["id"]: c for c in ctx["candidates"]}
    creates: list[dict[str, Any]] = []
    updates: dict[int, dict[str, Any]] = {}
    reviews: list[dict[str, Any]] = []

    def review(code: str, item: dict[str, Any], *, task_id=None, field=None, value=None, raw=None,
               seqs=None, cands=None) -> None:
        seqs = seqs or []
        reviews.append(
            {
                "reason_code": code,
                "task_id": task_id,
                "title": str(item.get("title") or "")[:200],
                "field": field,
                "proposed_value": None if value is None else str(value)[:200],
                "raw_text": raw,
                "evidence_seqs": seqs,
                "speaker": check.speaker(seqs),
                "candidate_ids": cands or [],
            }
        )

    def field_change(item: dict[str, Any], field: str, spec: Any, task_id=None, before: Any = None,
                     default_decision: str = "") -> Optional[dict[str, Any]]:
        """필드 하나를 검사합니다. 반영 가능하면 dict, 아니면 review를 남기고 None."""
        if not isinstance(spec, dict):
            return None
        decision = str(spec.get("decision") or default_decision).lower()
        code, seqs = check.evidence(spec.get("evidence_seqs") or item.get("evidence_seqs"))
        if field == "due":
            raw = str(spec.get("text") or "").strip()
            value: Any = raw or spec.get("date")
        elif field == "status":
            value = str(spec.get("value") or "").lower()
            raw = None
            if value not in {"done", "open"}:
                return None
        else:
            value = str(spec.get("value") or "").strip()
            raw = None
        if not value:
            return None
        if code:
            review(code, item, task_id=task_id, field=field, value=value, raw=raw, seqs=seqs)
            return None
        if decision != "agreed":
            review("proposal", item, task_id=task_id, field=field, value=value, raw=raw, seqs=seqs)
            return None
        if check.is_question_only(seqs):
            review("question", item, task_id=task_id, field=field, value=value, raw=raw, seqs=seqs)
            return None
        if field == "assignee":
            if not check.assignee_supported(value, seqs):
                review("not_supported", item, task_id=task_id, field=field, value=value, seqs=seqs)
                return None
            value = check.assignee_value(value)
        if field == "due":
            if not raw or not any(_norm(raw) in _norm(t) for t in check.texts(seqs)):
                review("not_supported", item, task_id=task_id, field=field, value=value, raw=raw or None, seqs=seqs)
                return None
            resolved = resolve_date(raw, check.ref_date(seqs))
            if resolved is None:
                review("date_unresolved", item, task_id=task_id, field=field, value=raw, raw=raw, seqs=seqs)
                return None
            value = resolved.isoformat()
        if before is not None and _norm(before) == _norm(value):
            return None  # 이미 같은 값: 변경 아님
        return {"value": value, "raw_text": raw, "evidence_seqs": seqs, "speaker": check.speaker(seqs)}

    for item in (raw_items or [])[:30]:
        if not isinstance(item, dict):
            continue
        match = str(item.get("match") or "").lower()
        changes = item.get("changes") if isinstance(item.get("changes"), dict) else {}
        cand_ids = [c for c in _seqs(item.get("candidate_ids")) if c in candidates]

        if match == "ambiguous":
            _, seqs = check.evidence(item.get("evidence_seqs"))
            review("ambiguous", item, seqs=seqs, cands=cand_ids)
            continue

        if match == "existing":
            task_ids = _seqs(item.get("task_id"))
            task_id = task_ids[0] if task_ids else None
            if task_id not in candidates:
                # 다른 정기 회의의 id이거나 없는 id: id는 저장하지 않습니다.
                _, seqs = check.evidence(item.get("evidence_seqs"))
                review("invalid_candidate", item, seqs=seqs)
                continue
            cand = candidates[task_id]
            item = {**item, "title": cand["title"]}
            if cand["from_this_session"]:
                # 다시 분석: 이 회차가 만든 할 일 → 새 할 일과 같은 규칙으로 다시 등록
                match = "new"
            else:
                fields = {}
                for field in task_store.FIELDS:
                    ch = field_change(item, field, changes.get(field), task_id=task_id, before=cand.get(field))
                    if ch:
                        fields[field] = ch
                if fields:
                    updates.setdefault(task_id, {}).update(fields)
                continue

        if match == "new":
            title = str(item.get("title") or "").strip()[:200]
            if not title:
                continue
            item = {**item, "title": title}
            reuse_id = None
            task_ids = _seqs(item.get("task_id"))
            if task_ids and task_ids[0] in candidates and candidates[task_ids[0]]["from_this_session"]:
                reuse_id = task_ids[0]
            decision = str(item.get("decision") or "agreed").lower()
            code, seqs = check.evidence(item.get("evidence_seqs"))
            if code:
                # 할 일 수준 근거가 없으면 필드 근거를 모읍니다.
                field_seqs = []
                for spec in changes.values():
                    if isinstance(spec, dict):
                        field_seqs += _seqs(spec.get("evidence_seqs"))
                code, seqs = check.evidence(field_seqs)
            if code:
                review(code, item, seqs=seqs)
                continue
            if decision != "agreed" or check.is_question_only(seqs):
                review("proposal" if decision != "agreed" else "question", item, seqs=seqs)
                continue
            if reuse_id is None:
                key = _title_key(title)
                # 다시 분석: 이 회차가 지난번에 만든 할 일과 제목이 같으면 그 id를 다시 씁니다.
                own = [
                    c["id"] for c in ctx["candidates"]
                    if c["from_this_session"]
                    and difflib.SequenceMatcher(None, key, _title_key(c["title"])).ratio() >= 0.8
                    and all(x["reuse_id"] != c["id"] for x in creates)
                ]
                if own:
                    reuse_id = own[0]
            if reuse_id is None:
                similar = [
                    c["id"] for c in ctx["candidates"]
                    if not c["from_this_session"]
                    and difflib.SequenceMatcher(None, key, _title_key(c["title"])).ratio() >= 0.8
                ]
                if similar:
                    review("similar_existing", item, seqs=seqs, cands=similar)
                    continue
                if any(difflib.SequenceMatcher(None, key, _title_key(c["title"])).ratio() >= 0.9 for c in creates):
                    continue  # 같은 응답 안의 중복
            fields = {}
            for field in ("assignee", "due"):
                ch = field_change(item, field, changes.get(field), task_id=reuse_id, default_decision="agreed")
                if ch:
                    fields[field] = ch
            creates.append(
                {"reuse_id": reuse_id, "title": title, "evidence_seqs": seqs, "speaker": check.speaker(seqs),
                 "fields": fields}
            )
    return {"creates": creates, "updates": updates, "reviews": reviews}


# ── 반영 ─────────────────────────────────────────────────────

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _series_lock(series_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(series_id, threading.Lock())


class StaleContext(RuntimeError):
    """분석하는 동안 회차가 다른 정기 회의로 옮겨졌거나 회의록이 바뀌었을 때."""


def apply(ctx: dict[str, Any], raw_items: list[Any]) -> dict[str, Any]:
    meeting_id = ctx["meeting_id"]
    series_id = ctx["series_id"]
    with _series_lock(series_id):
        meeting = db.get_meeting(meeting_id)
        if not meeting or meeting.get("series_id") != series_id:
            raise StaleContext("meeting moved or deleted")
        if _transcript_hash(meeting.get("transcript") or []) != ctx["transcript_hash"]:
            raise StaleContext("transcript changed during analysis")
        plan = validate(ctx, meeting, raw_items)
        ts = db.now_kst()
        # 한 트랜잭션: 예외가 나면 db.connect()가 rollback 하므로 현재값과 이력이 함께 되돌아갑니다.
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            touched = set(
                r[0] for r in conn.execute(
                    "SELECT DISTINCT task_id FROM task_changes WHERE meeting_id = ?", (meeting_id,)
                )
            )
            touched |= {r[0] for r in conn.execute(
                "SELECT id FROM tracked_tasks WHERE created_meeting_id = ?", (meeting_id,)
            )}
            # 이 회차의 지난 기록을 지웁니다. 단, 이 회차가 만든 할 일을 이후 회차가 이미 이어받았다면
            # 그 '초기 등록' 기록은 남깁니다(이번에 다시 찾으면 아래에서 덮어씁니다).
            # 그래야 이후 회차 이력의 '이전 값'이 비지 않습니다.
            conn.execute(
                """
                DELETE FROM task_changes WHERE meeting_id = ? AND NOT (
                    kind = 'created' AND task_id IN (
                        SELECT task_id FROM task_changes WHERE meeting_id != ?
                    )
                )
                """,
                (meeting_id, meeting_id),
            )
            conn.execute("DELETE FROM task_reviews WHERE meeting_id = ?", (meeting_id,))

            def put(task_id: int, field: str, kind: str, ch: dict[str, Any]) -> None:
                conn.execute(
                    """
                    INSERT INTO task_changes (task_id, series_id, meeting_id, field, kind, new_value,
                                              raw_text, speaker, evidence_seqs, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(task_id, meeting_id, field) DO UPDATE SET
                        kind = excluded.kind, new_value = excluded.new_value, raw_text = excluded.raw_text,
                        speaker = excluded.speaker, evidence_seqs = excluded.evidence_seqs
                    """,
                    (task_id, series_id, meeting_id, field, kind, ch["value"], ch.get("raw_text"),
                     ch.get("speaker"), json.dumps(ch["evidence_seqs"]), ts),
                )
                touched.add(task_id)

            created_ids = []
            for c in plan["creates"]:
                task_id = c["reuse_id"]
                row = conn.execute(
                    "SELECT series_id, created_meeting_id FROM tracked_tasks WHERE id = ?", (task_id,)
                ).fetchone() if task_id else None
                if not row or row["series_id"] != series_id or row["created_meeting_id"] != meeting_id:
                    cur = conn.execute(
                        "INSERT INTO tracked_tasks (series_id, title, status, created_meeting_id, created_at, updated_at) "
                        "VALUES (?, ?, 'open', ?, ?, ?)",
                        (series_id, c["title"], meeting_id, ts, ts),
                    )
                    task_id = int(cur.lastrowid)
                created_ids.append(task_id)
                put(task_id, "status", "created",
                    {"value": "open", "evidence_seqs": c["evidence_seqs"], "speaker": c["speaker"]})
                for field, ch in c["fields"].items():
                    put(task_id, field, "created", ch)

            for task_id, fields in plan["updates"].items():
                row = conn.execute(
                    "SELECT series_id, created_meeting_id FROM tracked_tasks WHERE id = ?", (task_id,)
                ).fetchone()
                if not row or row["series_id"] != series_id or row["created_meeting_id"] > meeting_id:
                    continue  # 저장 직전 재확인: 다른 정기 회의나 이후 회차의 할 일이면 반영하지 않음
                for field, ch in fields.items():
                    put(task_id, field, "changed", ch)

            for r in plan["reviews"]:
                task_id = r["task_id"]
                if task_id is not None:
                    row = conn.execute("SELECT series_id FROM tracked_tasks WHERE id = ?", (task_id,)).fetchone()
                    if not row or row["series_id"] != series_id:
                        task_id = None
                conn.execute(
                    """
                    INSERT INTO task_reviews (series_id, meeting_id, task_id, candidate_ids, title, field,
                        proposed_value, raw_text, reason_code, speaker, evidence_seqs, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (series_id, meeting_id, task_id, json.dumps(r["candidate_ids"]), r["title"], r["field"],
                     r["proposed_value"], r["raw_text"], r["reason_code"], r["speaker"],
                     json.dumps(r["evidence_seqs"]), ts),
                )
            conn.execute(
                "INSERT INTO task_runs (meeting_id, series_id, candidates, ran_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(meeting_id) DO UPDATE SET series_id = excluded.series_id, "
                "candidates = excluded.candidates, ran_at = excluded.ran_at",
                (meeting_id, series_id, len(ctx["candidates"]), ts),
            )
            for task_id in touched:
                task_store.recompute_task(conn, task_id, ts)
    return {
        "created": len(plan["creates"]),
        "updated": sum(len(f) for f in plan["updates"].values()),
        "reviews": len(plan["reviews"]),
        "candidates": len(ctx["candidates"]),
    }


def drop_session(meeting_id: int) -> None:
    """회의록을 통째로 바꿀 때: 이 회차의 변경 기록은 옛 발언 번호를 가리키므로 지웁니다."""
    meeting = db.get_meeting(meeting_id)
    if not meeting or not meeting.get("series_id"):
        return
    with _series_lock(int(meeting["series_id"])):
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            task_store.drop_session(conn, meeting_id, db.now_kst())
