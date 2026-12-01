"""브리핑 HTML → 판단 스냅샷(claims) 추출.

이 파일은 '완전 자동 NLU'가 아니다. 브리핑에서 정형적으로 반복되는 두 곳만 규칙으로 읽는다.
  1) Today Checklist의 '가격 기준' 행 → CHECK 주장(기준값 방어/이탈)
  2) 헤드라인/핵심 결론의 방향 어구 → DIRECTIONAL 후보(사람 검토 필요)

추출 결과는 반드시 review.needs_human_review 플래그와 함께 저장한다. 문장 하나에 여러 종목이
묶여 있거나 '4,800·4,900'처럼 범위가 오면 기계가 임의로 고르지 않고 검토 대상으로 넘긴다.
애매한 문장은 억지로 주장으로 만들지 않는다. 채점표가 거짓말이 되는 첫 번째 경로가
'브리핑이 하지 않은 말을 주장으로 옮기는 것'이기 때문이다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:  # 패키지로 부를 때
    from .claim import canonical_claim_id as claim_id
    from .gate import brief_day, strip_tags
except ImportError:  # 스크립트로 부를 때
    from claim import canonical_claim_id as claim_id
    from gate import brief_day, strip_tags

INSTRUMENTS = [
    {"pattern": r"KOSPI(?!\s*200)", "symbol": "^KS11", "name": "KOSPI", "market": "KRX", "direction": "AT_OR_ABOVE"},
    {"pattern": r"KOSDAQ", "symbol": "^KQ11", "name": "KOSDAQ", "market": "KRX", "direction": "AT_OR_ABOVE"},
    {"pattern": r"Samsung Electronics|삼성전자", "symbol": "005930.KS", "name": "삼성전자", "market": "KRX", "direction": "AT_OR_ABOVE"},
    {"pattern": r"SK hynix|SK하이닉스|하이닉스", "symbol": "000660.KS", "name": "SK하이닉스", "market": "KRX", "direction": "AT_OR_ABOVE"},
    {"pattern": r"USD/KRW|원/달러|원달러", "symbol": "KRW=X", "name": "USD/KRW", "market": "MACRO", "direction": "AT_OR_BELOW"},
    {"pattern": r"한국장|한국 증시|코스피", "symbol": "^KS11", "name": "KOSPI", "market": "KRX", "direction": "AT_OR_ABOVE"},
]

SCALE = {"억": 100_000_000, "만": 10_000, "천": 1_000}
AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(억|만|천)?")
NUMBER = re.compile(r"\d[\d.]*(?:\s*[억만천]\s*\d[\d.]*)*\s*[억만천]?")
SENTENCE_END = re.compile(r"(?<=[.?!])\s+")

DIRECTION_WORDS = {
    "UP": ("출발 가능성이 높", "반등 출발", "상승 출발", "우호적 출발", "강세 출발", "갭 상승"),
    "DOWN": ("하방", "갭 하락", "약세 출발", "하락 출발", "위험을 높인다"),
}


def parse_amount(text: str) -> float | None:
    """'19만5천원' '1,335원' '5,100' 같은 표기를 숫자로 바꾼다."""
    total = 0.0
    seen = False
    for number, scale in AMOUNT.findall(text):
        value = float(number.replace(",", ""))
        total += value * SCALE.get(scale or "", 1)
        seen = True
    return total if seen else None


def price_rows(text: str) -> list[str]:
    lines = text.split("\n")
    rows: list[str] = []
    for index, line in enumerate(lines):
        if line.strip() != "가격 기준":
            continue
        collected: list[str] = []
        for follow in lines[index + 1 : index + 5]:
            stripped = follow.strip()
            if not stripped:
                continue
            # 다음 섹션 번호가 나오면 여기서 끊는다.
            if collected and re.match(r"^\d{2}\s", stripped):
                break
            collected.append(stripped)
            if stripped.endswith(("?", ".")):
                break
        if collected:
            rows.append(" ".join(collected))
    return rows


def extract_amounts(segment: str) -> list[float]:
    """한 구절에서 금액을 뽑는다. '19만5천원'은 하나의 금액으로 합산한다."""
    tail = segment
    instrument = next((item for item in INSTRUMENTS if re.search(item["pattern"], segment)), None)
    if instrument is not None:
        tail = segment[re.search(instrument["pattern"], segment).end() :]
    values = [parse_amount(match.group()) for match in NUMBER.finditer(tail)]
    return [value for value in values if value]


def _instrument_block(instrument: dict) -> dict:
    return {
        "market": instrument["market"],
        "symbol": instrument["symbol"].replace("^", "").replace(".KS", "") or instrument["symbol"],
        "name": instrument["name"],
        "yahoo_symbol": instrument["symbol"],
    }


def _base_claim(*, source: dict, decision_at: str, as_of: str) -> dict:
    return {
        "schema_version": 1,
        "source": dict(source),
        "decision_at": decision_at,
        "as_of": as_of,
        "benchmark": None,
        "target": None,
        "stop": None,
        "cost_bps": 0,
        "evidence": [],
        "extractor": {"method": "rule", "version": "brief-extract-v1"},
        "review": {"needs_human_review": False, "note": None},
        "supersedes": None,
    }


def claims_from_price_row(row: str, *, source: dict, decision_at: str, as_of: str) -> list[dict]:
    claims: list[dict] = []
    # 천 단위 쉼표를 먼저 없앤다. 남은 쉼표·가운데점만 항목 구분자다.
    cleaned = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", row)
    last: dict | None = None
    for segment in re.split(r"[·,]", cleaned):
        segment = segment.strip()
        if not segment:
            continue
        instrument = next((item for item in INSTRUMENTS if re.search(item["pattern"], segment)), None)
        amounts = extract_amounts(segment)
        if instrument is None:
            # 'KOSPI 4800·4900'처럼 종목명이 생략된 두 번째 값은 앞 항목의 범위로 본다.
            if last is not None and amounts:
                level = float(last["level"])
                lower = min([level, *amounts])
                last["level"] = f"{lower:.0f}" if lower == int(lower) else f"{lower:g}"
                last["review"]["needs_human_review"] = True
                last["review"]["note"] = f"범위 표기 {sorted({level, *amounts})} → 낮은 값 사용"
                last["claim_id"] = claim_id(last)
            continue
        if not amounts:
            continue
        level = min(amounts)
        claim = _base_claim(source=source, decision_at=decision_at, as_of=as_of)
        claim.update(
            {
                "claim_kind": "CHECK",
                "instrument": _instrument_block(instrument),
                "direction": instrument["direction"],
                "level": f"{level:.0f}" if level == int(level) else f"{level:g}",
                "measure": "SESSION_CLOSE_LEVEL",
                "entry": {"price_type": "SESSION_CLOSE", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
                "horizon": {"unit": "SESSION", "value": 1},
                "quote_text": row.strip(),
            }
        )
        claim["claim_id"] = claim_id(claim)
        claims.append(claim)
        last = claim
    return claims


def claims_from_conclusion(text: str, *, source: dict, decision_at: str, as_of: str) -> list[dict]:
    """방향 어구가 명시된 문장만 후보로 만든다. 애매하면 만들지 않는다."""
    sentences = [line.strip() for line in text.split("\n") if len(line.strip()) > 12]
    sentences = [part for sentence in sentences for part in SENTENCE_END.split(sentence) if len(part.strip()) > 8]
    claims: list[dict] = []
    for sentence in sentences:
        direction = next((key for key, words in DIRECTION_WORDS.items() if any(word in sentence for word in words)), None)
        if direction is None:
            continue
        instrument = next((item for item in INSTRUMENTS if re.search(item["pattern"], sentence)), None)
        if instrument is None:
            continue
        claim = _base_claim(source=source, decision_at=decision_at, as_of=as_of)
        claim.update(
            {
                "claim_kind": "DIRECTIONAL",
                "instrument": _instrument_block(instrument),
                "direction": direction,
                "level": None,
                "measure": "OPEN_VS_PRIOR_CLOSE",
                "entry": {"price_type": "NEXT_SESSION_OPEN", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
                "quote_text": sentence,
                "review": {"needs_human_review": True, "note": "방향 어구 기반 후보. 기준 문장 확인 필요"},
            }
        )
        for sessions in (1, 5, 20):
            horizon_claim = json.loads(json.dumps(claim))
            horizon_claim["horizon"] = {"unit": "SESSION", "value": sessions}
            horizon_claim["claim_id"] = claim_id(horizon_claim)
            claims.append(horizon_claim)
    return claims


def extract(
    brief: Path,
    *,
    repo_root: Path | None = None,
    repo: str = "hero1356-kor/stock-broadcast-catchup",
    commit_sha: str = "0" * 40,
) -> dict:
    html = brief.read_text(encoding="utf-8")
    text = strip_tags(html)
    day = brief_day(brief)
    hhmm = brief.stem.split("-")[3] if len(brief.stem.split("-")) > 3 else "0530"
    decision_at = f"{day}T{hhmm[:2]}:{hhmm[2:]}:00+09:00"
    cut = re.search(r"DATA CUT\s*[·:]\s*(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})", text)
    as_of = f"{cut.group(1)}T{cut.group(2)}:00+09:00" if cut else decision_at

    root = Path(repo_root).resolve() if repo_root else None
    try:
        relative = str(brief.resolve().relative_to(root)) if root else brief.name
    except ValueError:
        relative = brief.name

    source = {
        "kind": "BRIEF",
        "repo": repo,
        "path": relative,
        "commit_sha": commit_sha,
        "channel": brief.parent.name,
        "permalink": None,
    }
    claims: list[dict] = []
    for row in price_rows(text):
        claims.extend(claims_from_price_row(row, source=source, decision_at=decision_at, as_of=as_of))
    if "핵심 결론" in text:
        index = text.find("핵심 결론")
        claims.extend(claims_from_conclusion(text[index : index + 900], source=source, decision_at=decision_at, as_of=as_of))
    # DATA CUT이 없으면 as_of는 발행 시각을 그대로 쓴 추정값이다. 그 사실을 스냅샷에 남긴다.
    basis = "DATA_CUT" if cut else "DECISION_ASSUMED"
    for claim in claims:
        claim["as_of_basis"] = basis
    return {"brief": str(brief), "decision_at": decision_at, "as_of": as_of, "as_of_basis": basis, "claims": claims}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="브리핑 → 판단 스냅샷 후보 추출")
    parser.add_argument("briefs", nargs="+", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("claims"))
    parser.add_argument("--repo-root", type=Path, default=None)
    args = parser.parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for brief in args.briefs:
        payload = extract(brief, repo_root=args.repo_root)
        target = args.out_dir / f"{brief.stem}.claims.json"
        target.write_text(json.dumps(payload["claims"], ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{target}  claims={len(payload['claims'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
