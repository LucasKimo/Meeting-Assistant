"""오래 걸리는 작업(전사·분석)의 진행률을 화면에 알려 주는 작은 작업 관리자.

흐름
----
1. API가 Job을 만들고 바로 job id를 돌려줍니다(요청이 몇 분씩 묶여 있지 않게).
2. 실제 일은 백그라운드 스레드에서 돌고, 단계마다 job.report(진행률, 문구)를 부릅니다.
3. 화면은 GET .../jobs/{id}를 0.5초마다 불러 진행 막대와 %를 그립니다.

진행률은 실제로 센 값만 씁니다(끝난 노드 수, 전사한 조각 수, pyannote 단계 등).
모델 로딩이나 LLM 답변 한 번처럼 안쪽을 알 수 없는 구간은 그 단계가 시작될 때의 값에
머물고, active=True로 "진행 중"만 알립니다. 화면은 이때 막대를 움직이는 무늬로 보여 줍니다.

작업 기록은 메모리에만 있고 프로세스를 다시 켜면 사라집니다. 오래된 것은 MAX_JOBS개를
넘으면 지웁니다. Backend와 ASR 서버가 각자 자기 JobStore를 가집니다.
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from typing import Any, Callable

from shared.i18n import get_lang, reset_lang, set_lang

MAX_JOBS = 100


class Job:
    def __init__(self, kind: str) -> None:
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.status = "running"  # running | done | error
        self.progress = 0.0  # 0..100
        self.message = ""
        self.active = True  # True while a step with unknown inner progress is running
        self.result: Any = None
        self.error: str | None = None
        self.created = time.time()
        self.updated = self.created
        self._lock = threading.Lock()

    def report(self, progress: float | None = None, message: str | None = None, active: bool = True) -> None:
        with self._lock:
            if progress is not None:
                # never go backwards
                self.progress = max(self.progress, min(100.0, float(progress)))
            if message is not None:
                self.message = message
            self.active = active
            self.updated = time.time()

    def span(self, start: float, end: float) -> Callable[[float, str | None], None]:
        """0..1 사이 값을 이 작업의 start..end % 구간으로 옮겨 보고하는 함수를 돌려줍니다."""

        def _report(fraction: float, message: str | None = None) -> None:
            fraction = max(0.0, min(1.0, fraction))
            self.report(start + (end - start) * fraction, message)

        return _report

    def public(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "status": self.status,
                "progress": round(self.progress, 1),
                "message": self.message,
                "active": self.active and self.status == "running",
                "result": self.result if self.status == "done" else None,
                "error": self.error,
                "elapsed_sec": round(self.updated - self.created, 1),
            }


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def start(self, kind: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Job:
        """fn(job, *args, **kwargs)를 스레드에서 실행합니다. 지금 요청의 화면 언어를 이어받습니다."""
        job = Job(kind)
        lang = get_lang()
        with self._lock:
            self._jobs[job.id] = job
            if len(self._jobs) > MAX_JOBS:
                for old in sorted(self._jobs.values(), key=lambda j: j.created)[: len(self._jobs) - MAX_JOBS]:
                    if old.status != "running":
                        self._jobs.pop(old.id, None)

        def _run() -> None:
            token = set_lang(lang)
            try:
                result = fn(job, *args, **kwargs)
                with job._lock:
                    job.result = result
                    job.status = "done"
                    job.progress = 100.0
                    job.active = False
                    job.updated = time.time()
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                detail = getattr(exc, "detail", None)
                with job._lock:
                    job.status = "error"
                    job.error = str(detail if isinstance(detail, str) else exc)[:500]
                    job.active = False
                    job.updated = time.time()
            finally:
                reset_lang(token)

        threading.Thread(target=_run, name=f"job-{kind}-{job.id[:6]}", daemon=True).start()
        return job
