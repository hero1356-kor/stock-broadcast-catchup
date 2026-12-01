#!/usr/bin/env python3
"""발행 전 브리핑 게이트 (얇은 명령줄 껍데기).

    python3 tools/brief_gate.py market-briefs/morning-0600/2026-12-02-0530.html
    python3 tools/brief_gate.py <브리핑.html> --json-out /tmp/gate.json --check-links

종료 코드 0 통과 / 1 실패 / 2 미확인. 발행 절차에서는 1이면 영구 링크를 만들지 않고 멈춘다.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.gate import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
