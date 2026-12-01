"""사후 채점기.

하는 일
- 불변 claim 스냅샷을 읽어, 정해진 규칙으로 진입 세션·청산 세션을 고르고 실제 종가로 채점한다.
- 결과는 claims 파일을 건드리지 않고 outcomes.jsonl에 append한다.
- 데이터가 없으면 0으로 대체하지 않고 NOT_EVALUABLE/PENDING으로 남긴다(이유 코드 포함).

하지 않는 일
- 미래 정보 사용: 진입 세션은 decision_at 시각 규칙으로만 정해지고, 그 세션의 봉이 없으면 미평가다.
- 서로 다른 주장 종류를 한 숫자로 합치기: DIRECTIONAL과 CHECK는 집계를 분리한다.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from .claim import validate_claim
    from .prices import BarSeries, PriceRouter, PriceSourceError
except ImportError:  # 스크립트 실행
    from claim import validate_claim
    from prices import BarSeries, PriceRouter, PriceSourceError

KST = timezone(timedelta(hours=9))
MARKET_OPEN = (9, 0)
FLAT_TOLERANCE = 0.005  # 0.5%


def _parse_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("decision_at requires an offset")
    return parsed


def _session_rule(claim: dict[str, Any], sessions: list[str]) -> tuple[str | None, list[str]]:
    """진입 세션과 그 세션까지의 가용 세션 목록을 고른다. 규칙은 claim에 적힌 것만 쓴다."""
    decision = _parse_dt(claim["decision_at"]).astimezone(KST)
    decision_date = decision.strftime("%Y-%m-%d")
    rule = (claim.get("entry") or {}).get("session_rule", "SAME_SESSION_IF_BEFORE_OPEN")
    if rule == "FIRST_SESSION_AFTER_DECISION":
        candidates = [day for day in sessions if day > decision_date]
    elif rule == "FIRST_SESSION_ON_OR_AFTER_DECISION":
        candidates = [day for day in sessions if day >= decision_date]
    else:  # SAME_SESSION_IF_BEFORE_OPEN
        before_open = (decision.hour, decision.minute) < MARKET_OPEN
        candidates = [day for day in sessions if day >= decision_date] if before_open else [
            day for day in sessions if day > decision_date
        ]
    return (candidates[0] if candidates else None), candidates


def _price(bar, field: str) -> float | None:
    if bar is None:
        return None
    value = getattr(bar, field, None)
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def _measure_return(
    series: BarSeries, measure: str, entry_date: str, exit_date: str, entry_type: str
) -> tuple[float | None, str | None, dict[str, Any]]:
    """수익률과 실패 이유를 함께 돌려준다. 값이 없으면 이유를 반드시 남긴다."""
    entry_bar = series.bar(entry_date)
    exit_bar = series.bar(exit_date)
    detail: dict[str, Any] = {"entry_date": entry_date, "exit_date": exit_date}

    if measure == "OPEN_VS_PRIOR_CLOSE":
        prior_days = [day for day in series.sessions if day < entry_date]
        if not prior_days:
            return None, "MISSING_PRIOR_SESSION", detail
        prior_close = series.close(prior_days[-1])
        entry_open = _price(entry_bar, "open")
        detail.update(prior_date=prior_days[-1], prior_close=prior_close, entry_price=entry_open)
        if prior_close is None or entry_open is None:
            return None, "MISSING_BAR_ENTRY", detail
        return entry_open / prior_close - 1.0, None, detail

    if measure == "SESSION_CLOSE_LEVEL":
        close = series.close(exit_date)
        detail["close"] = close
        if close is None:
            return None, "MISSING_BAR_EXIT", detail
        return close, None, detail

    if entry_type == "NEXT_SESSION_OPEN":
        entry_price = _price(entry_bar, "open")
    else:
        entry_price = series.close(entry_date)
    exit_price = series.close(exit_date)
    detail.update(entry_price=entry_price, exit_price=exit_price)
    if entry_price is None:
        return None, "MISSING_BAR_ENTRY", detail
    if exit_price is None:
        return None, "MISSING_BAR_EXIT", detail
    return exit_price / entry_price - 1.0, None, detail


def grade_claim(claim: dict[str, Any], series: BarSeries, benchmark: BarSeries | None) -> dict[str, Any]:
    """단일 claim 채점. 반환값은 outcomes.jsonl의 한 행이다."""
    outcome: dict[str, Any] = {
        "claim_id": claim.get("claim_id"),
        "source_path": (claim.get("source") or {}).get("path"),
        "claim_kind": claim.get("claim_kind"),
        "direction": claim.get("direction"),
        "instrument_name": (claim.get("instrument") or {}).get("name"),
        "level": claim.get("level"),
        "horizon_sessions": (claim.get("horizon") or {}).get("value"),
        "graded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price_source": series.source,
        "price_fetched_at": series.fetched_at,
    }

    problems = validate_claim(claim)
    if problems:
        outcome.update(status="NOT_EVALUABLE", reason_code="INVALID_CLAIM", detail=",".join(problems))
        return outcome

    if claim["claim_kind"] in {"ACTION", "CONDITIONAL", "FACT"}:
        outcome.update(
            status="SKIPPED",
            reason_code="NON_PRICE_CLAIM",
            detail=f"{claim['claim_kind']} 주장은 가격으로 채점하지 않는다. 별도 집계 규칙을 쓴다.",
        )
        return outcome

    sessions = series.sessions
    entry_date, candidates = _session_rule(claim, sessions)
    if entry_date is None:
        # 심볼 데이터는 있는데 아직 그 뒤 세션이 없다면 미평가가 아니라 '대기'다.
        decision_day = _parse_dt(claim["decision_at"]).astimezone(KST).strftime("%Y-%m-%d")
        if sessions and decision_day >= sessions[-1]:
            outcome.update(status="PENDING", reason_code="WAITING_FOR_SESSION")
        else:
            outcome.update(status="PENDING", reason_code="WAITING_FOR_MARKET_DATA")
        return outcome

    measure = claim.get("measure") or ("SESSION_CLOSE_LEVEL" if claim["claim_kind"] == "CHECK" else "ENTRY_TO_EXIT")
    horizon = int(claim["horizon"]["value"])
    # 갭 방향(전일 종가→시가)은 1세션에서만 의미가 있다. 더 긴 기간은 진입가→만기 종가로 채점한다.
    if measure == "OPEN_VS_PRIOR_CLOSE" and horizon > 1:
        measure = "ENTRY_TO_EXIT"
    entry_index = candidates.index(entry_date)
    exit_index = entry_index + horizon - 1
    if exit_index >= len(candidates):
        outcome.update(
            status="PENDING",
            reason_code="HORIZON_NOT_REACHED",
            detail=f"필요 세션 {horizon}개, 현재 확보 {len(candidates) - entry_index}개",
        )
        return outcome
    exit_date = candidates[exit_index]

    value, reason, detail = _measure_return(
        series, measure, entry_date, exit_date, (claim.get("entry") or {}).get("price_type", "SESSION_CLOSE")
    )
    outcome.update(measure=measure, **detail)
    if reason:
        outcome.update(status="NOT_EVALUABLE", reason_code=reason)
        return outcome

    cost_bps = float(claim.get("cost_bps") or 0.0)
    gross = value if measure == "SESSION_CLOSE_LEVEL" else value - cost_bps / 10_000.0
    outcome["gross"] = round(gross, 6)

    hit, hit_rule = _hit(claim, gross, value)
    outcome.update(status="GRADED", hit=hit, hit_rule=hit_rule)

    benchmark_spec = claim.get("benchmark")
    if benchmark_spec and benchmark is not None and measure != "SESSION_CLOSE_LEVEL":
        bench_value, bench_reason, bench_detail = _measure_return(
            benchmark, measure, entry_date, exit_date, (claim.get("entry") or {}).get("price_type", "SESSION_CLOSE")
        )
        if bench_reason:
            outcome.update(
                status="NOT_EVALUABLE",
                reason_code="MISSING_BENCHMARK",
                detail=bench_reason,
                benchmark_detail=bench_detail,
            )
            return outcome
        excess = gross - bench_value
        outcome["benchmark_return"] = round(bench_value, 6)
        outcome["excess_return"] = round(excess, 6)
        if claim["direction"] in {"RELATIVE_UP", "RELATIVE_DOWN"}:
            outcome["hit"] = excess > 0 if claim["direction"] == "RELATIVE_UP" else excess < 0
            outcome["hit_rule"] = f"{claim['direction']} by excess_return"
    return outcome


def _hit(claim: dict[str, Any], gross: float, raw_value: float) -> tuple[bool | None, str]:
    direction = claim["direction"]
    if claim.get("measure") == "SESSION_CLOSE_LEVEL" or claim["claim_kind"] == "CHECK":
        level = claim.get("level")
        if level is None:
            return None, "level absent"
        level_value = float(level)
        if direction == "AT_OR_ABOVE":
            return raw_value >= level_value, f"close >= {level_value}"
        if direction == "AT_OR_BELOW":
            return raw_value <= level_value, f"close <= {level_value}"
        return None, f"CHECK direction {direction} is not comparable to a level"
    if direction == "UP":
        return gross > 0, "return > 0"
    if direction == "DOWN":
        return gross < 0, "return < 0"
    if direction == "FLAT":
        return abs(gross) <= FLAT_TOLERANCE, f"|return| <= {FLAT_TOLERANCE}"
    if direction in {"RELATIVE_UP", "RELATIVE_DOWN"}:
        return None, "relative direction needs a benchmark"
    return None, f"direction {direction} is not price-scored"


def load_claims(paths: list[Path]) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    for path in paths:
        if path.is_dir():
            for file in sorted(path.glob("*.json")):
                payload = json.loads(file.read_text(encoding="utf-8"))
                claims.extend(payload if isinstance(payload, list) else [payload])
        else:
            payload = json.loads(path.read_text(encoding="utf-8"))
            claims.extend(payload if isinstance(payload, list) else [payload])
    return claims


def claim_files(directory: Path) -> list[Path]:
    return sorted(Path(directory).glob("*.json"))


def required_symbols(claims: list[dict[str, Any]]) -> list[str]:
    symbols: set[str] = set()
    for claim in claims:
        symbol = (claim.get("instrument") or {}).get("yahoo_symbol")
        if symbol:
            symbols.add(symbol)
        bench = (claim.get("benchmark") or {}).get("yahoo_symbol")
        if bench:
            symbols.add(bench)
    return sorted(symbols)


def load_series(claims: list[dict[str, Any]], cache_dir: Path, *, refresh: bool = False) -> tuple[dict[str, BarSeries], dict[str, str]]:
    """필요한 심볼을 모두 읽는다. 실패한 심볼은 이유와 함께 돌려주고 계속 간다."""
    source = PriceRouter(cache_dir)
    series: dict[str, BarSeries] = {}
    errors: dict[str, str] = {}
    for symbol in required_symbols(claims):
        try:
            series[symbol] = source.load(symbol, refresh=refresh)
        except PriceSourceError as error:
            errors[symbol] = str(error)
    return series, errors


def run(
    claims: list[dict[str, Any]],
    cache_dir: Path,
    *,
    refresh: bool = False,
    series: dict[str, BarSeries] | None = None,
) -> list[dict[str, Any]]:
    errors: dict[str, str] = {}
    if series is None:
        series, errors = load_series(claims, cache_dir, refresh=refresh)
    outcomes: list[dict[str, Any]] = []
    for claim in claims:
        symbol = (claim.get("instrument") or {}).get("yahoo_symbol")
        if not symbol or symbol not in series:
            outcomes.append(
                {
                    "claim_id": claim.get("claim_id"),
                    "source_path": (claim.get("source") or {}).get("path"),
                    "claim_kind": claim.get("claim_kind"),
                    "instrument_name": (claim.get("instrument") or {}).get("name"),
                    "direction": claim.get("direction"),
                    "level": claim.get("level"),
                    "horizon_sessions": (claim.get("horizon") or {}).get("value"),
                    "graded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "status": "NOT_EVALUABLE",
                    "reason_code": "PRICE_SOURCE_UNAVAILABLE" if symbol in errors else "NO_PRICE_SYMBOL",
                    "detail": errors.get(symbol),
                }
            )
            continue
        bench_symbol = (claim.get("benchmark") or {}).get("yahoo_symbol")
        outcomes.append(grade_claim(claim, series[symbol], series.get(bench_symbol) if bench_symbol else None))
    return outcomes


def latest_outcomes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """claim별 마지막 채점 결과만 남긴다(outcomes.jsonl은 append 전용 일지)."""
    latest: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for row in rows:
        key = row.get("claim_id") or json.dumps(
            [row.get("source_path"), row.get("claim_kind"), row.get("instrument_name"), row.get("level")],
            ensure_ascii=False,
        )
        if key not in latest:
            order.append(key)
        latest[key] = row
    return [latest[key] for key in order]


def summarise(outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    """종류별로 분리 집계한다. 하나의 '적중률'로 섞지 않는다."""
    buckets: dict[str, dict[str, int]] = {}
    for row in outcomes:
        bucket = buckets.setdefault(
            row.get("claim_kind") or "UNKNOWN",
            {"GRADED": 0, "hit": 0, "miss": 0, "PENDING": 0, "NOT_EVALUABLE": 0, "SKIPPED": 0},
        )
        status = row.get("status", "NOT_EVALUABLE")
        bucket[status] = bucket.get(status, 0) + 1
        if status == "GRADED":
            if row.get("hit") is True:
                bucket["hit"] += 1
            elif row.get("hit") is False:
                bucket["miss"] += 1
    return buckets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="claim 스냅샷 사후 채점")
    parser.add_argument("--claims", nargs="+", required=True, type=Path)
    parser.add_argument("--prices-cache", type=Path, default=Path("market-briefs/morning-0600/scoreboard/prices"))
    parser.add_argument("--out", type=Path, default=None, help="outcomes.jsonl 경로. 없으면 출력만 한다.")
    parser.add_argument("--refresh", action="store_true", help="캐시를 무시하고 다시 받는다.")
    args = parser.parse_args(argv)

    claims = load_claims(args.claims)
    outcomes = run(claims, args.prices_cache, refresh=args.refresh)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("a", encoding="utf-8") as file:
            for row in outcomes:
                file.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"summary": summarise(outcomes), "outcomes": outcomes}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
