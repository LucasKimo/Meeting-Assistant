"""Fixed script participants read when enrolling a voice."""

from shared import config

ENROLL_PROMPT_KO = (
    "안녕하세요. 저는 이번 회의 참가자입니다. "
    "제 목소리를 등록하기 위해 이 문장을 또박또박 읽겠습니다."
)
ENROLL_PROMPT_EN = (
    "Hello. I am a participant in this meeting. "
    "I am reading this sentence clearly so the system can learn my voice."
)
# 등록 문장은 실시간 인식 언어(WHISPER_LANGUAGE)를 따릅니다.
ENROLL_PROMPT = ENROLL_PROMPT_KO if config.WHISPER_LANGUAGE == "korean" else ENROLL_PROMPT_EN
