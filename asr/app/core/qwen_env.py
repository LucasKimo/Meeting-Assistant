"""ASR 프로세스에서만 qwen-asr용 패키지 폴더를 import 경로 맨 앞에 둡니다.

왜 따로 두나
-----------
qwen-asr 0.0.6은 transformers==4.57.6을 고정합니다. 메인 .venv에는 Backend의 Whisper와
pyannote가 쓰는 transformers 5.x / huggingface_hub 2.x가 있어서, 같은 곳에 설치하면
그쪽이 내려가 실시간 회의가 깨질 수 있습니다. 그래서 qwen-asr와 그 의존성은
.qwen-asr-libs 폴더에 따로 설치하고(requirements-qwen-asr.txt 참고), PyTorch CUDA는
메인 .venv 것을 그대로 씁니다.

이 폴더를 앞에 두면 ASR 프로세스의 transformers는 4.57.6, huggingface_hub는 0.36.2가 됩니다.
pyannote.audio 4.x(huggingface_hub>=0.28.1)도 이 조합에서 동작하는 것을 확인했습니다.

transformers나 huggingface_hub가 이미 import된 뒤에는 경로를 바꿔도 소용이 없으므로,
asr/app/main.py가 다른 모듈을 import하기 전에 activate()를 부릅니다.
"""

from __future__ import annotations

import sys

from shared import config


def activate() -> bool:
    if config.ASR_BACKEND != "transformers":
        return False
    libs = config.QWEN_ASR_LIBS
    if not libs.is_dir():
        print(f"[ASR] {libs} 가 없습니다. requirements-qwen-asr.txt 의 설치 명령을 먼저 실행하세요.")
        return False
    if str(libs) in sys.path:
        return True  # already active (uvicorn re-imports this module by name)
    if any(name in sys.modules for name in ("transformers", "huggingface_hub")):
        print("[ASR] transformers가 이미 import되어 qwen-asr 폴더를 앞에 둘 수 없습니다.")
        return False
    sys.path.insert(0, str(libs))
    return True
