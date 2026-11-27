"""진행률 조회(GET .../jobs/{id})가 0.5초마다 접근 로그에 찍히지 않게 합니다.

화면은 진행 막대를 그리려고 작업 상태를 계속 물어봅니다. 그 요청이 uvicorn 접근 로그를
덮으면 다른 기록을 보기 어려우므로, 성공한(2xx) 조회만 빼고 오류는 그대로 남깁니다.
"""

from __future__ import annotations

import logging
import re

_JOB_POLL = re.compile(r'"GET [^"]*/jobs/[0-9a-f]{32} HTTP/[\d.]+" 2\d\d')


class _SkipJobPolling(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _JOB_POLL.search(record.getMessage())


def install() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _SkipJobPolling) for f in logger.filters):
        logger.addFilter(_SkipJobPolling())
