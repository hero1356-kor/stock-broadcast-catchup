"""claim 스냅샷의 식별과 검증.

`claim_id`는 '무엇을 주장했는가'만의 해시다. 채점 결과·메타 필드는 절대 넣지 않는다.
같은 주장을 다시 추출하면 같은 id가 나와야 하고, 문장이 하나라도 달라지면 다른 id가 된다.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

REQUIRED_FIELDS = (
    "schema_version",
    "claim_id",
    "source",
    "decision_at",
    "as_of",
    "claim_kind",
    "instrument",
    "direction",
    "horizon",
    "quote_text",
    "extractor",
)

CLAIM_KINDS = {"FACT", "CHECK", "DIRECTIONAL", "CONDITIONAL", "ACTION"}
DIRECTIONS = {
    "UP",
    "DOWN",
    "FLAT",
    "AT_OR_ABOVE",
    "AT_OR_BELOW",
    "RELATIVE_UP",
    "RELATIVE_DOWN",
    "NONE",
}


def canonical_claim_id(payload: dict[str, Any]) -> str:
    basis = {
        "source_path": (payload.get("source") or {}).get("path"),
        "decision_at": payload.get("decision_at"),
        "claim_kind": payload.get("claim_kind"),
        "instrument": payload.get("instrument"),
        "direction": payload.get("direction"),
        "level": payload.get("level"),
        "measure": payload.get("measure"),
        "horizon": payload.get("horizon"),
        "benchmark": payload.get("benchmark"),
        "quote_text": payload.get("quote_text"),
    }
    encoded = json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "clm-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def validate_claim(payload: dict[str, Any]) -> list[str]:
    problems = [f"missing:{field}" for field in REQUIRED_FIELDS if field not in payload]
    if problems:
        return problems
    if payload.get("claim_kind") not in CLAIM_KINDS:
        problems.append("bad:claim_kind")
    if payload.get("direction") not in DIRECTIONS:
        problems.append("bad:direction")
    if not isinstance(payload.get("horizon", {}).get("value"), int):
        problems.append("bad:horizon")
    return problems
