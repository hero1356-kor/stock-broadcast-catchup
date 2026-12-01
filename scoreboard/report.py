"""채점 결과를 사람이 읽는 표로 바꾼다. 종류별로 절대 섞지 않는다.

화면 규칙
- 한 줄에 한 판단. 아이폰 세로 폭에서 가로 스크롤이 생기는 넓은 표를 만들지 않는다.
- 미평가·대기는 숨기지 않고 이유와 함께 남긴다.
- 표본 30건 미만이면 비율을 '성과'라고 부르지 않는다는 문장을 항상 붙인다.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

KIND_LABEL = {
    "CHECK": "기준값 방어",
    "DIRECTIONAL": "방향 예측",
    "FACT": "사실",
    "CONDITIONAL": "조건부",
    "ACTION": "실행 지침",
}
KIND_ORDER = ["CHECK", "DIRECTIONAL", "FACT", "CONDITIONAL", "ACTION"]
REASON_LABEL = {
    "WAITING_FOR_SESSION": "세션 미개장",
    "WAITING_FOR_MARKET_DATA": "시세 대기",
    "HORIZON_NOT_REACHED": "기간 미도달",
    "MISSING_BAR_EXIT": "청산 세션 봉 없음",
    "MISSING_BAR_ENTRY": "진입 세션 봉 없음",
    "MISSING_PRIOR_SESSION": "전일 봉 없음",
    "MISSING_BENCHMARK": "벤치마크 봉 없음",
    "PRICE_SOURCE_UNAVAILABLE": "시세 조회 실패",
    "NO_PRICE_SYMBOL": "가격 심볼 없음",
    "INVALID_CLAIM": "스냅샷 규격 위반",
    "NON_PRICE_CLAIM": "가격 채점 대상 아님",
}
SAMPLE_LIMIT = 30
SPOKEN_RULE = {
    "F01": "본문 파일",
    "F02": "음성용 텍스트",
    "F03": "파일명",
    "S01": "섹션 구성",
    "S02": "금지 문구",
    "S03": "기준 시각 표기",
    "S04": "핵심 결론 블록",
    "L01": "링크 주소",
    "T01": "음성용 텍스트 날짜",
    "T02": "음성용 텍스트 시각",
    "C01": "수익 보장 표현",
    "N01": "확인 불가 표기",
}
HORIZON_SPOKEN = {1: "하루 뒤", 5: "다섯 세션 뒤", 20: "스무 세션 뒤"}
SPOKEN_HORIZON = {1: "하루", 5: "5세션", 20: "20세션"}
KIND_TAG = {"CHECK": "기준값", "DIRECTIONAL": "방향"}


def _speak_date(day: str) -> str:
    parts = day.split("-")
    if len(parts) != 3:
        return day
    return f"{int(parts[1])}월 {int(parts[2])}일"


def _brief_date(claim: dict) -> str:
    path = (claim.get("source") or {}).get("path") or ""
    name = path.split("/")[-1]
    parts = name.split("-")
    return "-".join(parts[:3]) if len(parts) >= 3 else "?"


def verdict(row: dict | None) -> str:
    if row is None:
        return "미채점"
    status = row.get("status")
    if status == "GRADED":
        if row.get("hit") is True:
            return "적중"
        if row.get("hit") is False:
            return "빗나감"
        return "판정불가"
    if status == "PENDING":
        reason = REASON_LABEL.get(row.get("reason_code") or "", row.get("reason_code") or "")
        return f"대기·{reason}"
    if status == "SKIPPED":
        return "제외"
    reason = REASON_LABEL.get(row.get("reason_code") or "", row.get("reason_code") or "")
    return f"미평가·{reason}"


def _number(value: float | None) -> str:
    if value is None:
        return "—"
    if abs(value) >= 10:
        return f"{value:,.2f}"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def _level(value: float | None) -> str:
    """가격·지수는 정수면 소수점을 붙이지 않는다(4,800 / 1,334.79)."""
    if value is None:
        return "—"
    return f"{value:,.0f}" if float(value) == int(float(value)) else _number(value)


def describe(row: dict, claim: dict) -> str:
    """한 판단을 한 줄로. 술어(무엇을 말했나)와 판정 근거 숫자를 함께 둔다."""
    kind = claim.get("claim_kind")
    name = (claim.get("instrument") or {}).get("name") or "?"
    if kind == "CHECK":
        direction = "≥" if claim.get("direction") == "AT_OR_ABOVE" else "≤"
        level = float(claim["level"]) if claim.get("level") else None
        actual = row.get("close")
        text = f"{name} {direction} {_level(level)}"
        if isinstance(actual, (int, float)):
            gap = (actual - level) / level * 100 if level else 0
            text += f" · 실제 {_level(actual)} (기준 대비 {gap:+.2f}%)"
        return text
    if kind == "DIRECTIONAL":
        arrow = {"UP": "상승", "DOWN": "하락", "FLAT": "보합"}.get(claim.get("direction"), claim.get("direction"))
        horizon = (claim.get("horizon") or {}).get("value")
        text = f"{name} {arrow} {horizon}세션"
        gross = row.get("gross")
        if isinstance(gross, (int, float)) and row.get("measure") != "SESSION_CLOSE_LEVEL":
            text += f" · 실제 {gross * 100:+.2f}%"
        return text
    return f"{name} ({kind})"


def build(
    *,
    date_kst: str,
    channel: str,
    briefs: list[dict[str, Any]],
    gates: dict[str, dict[str, Any]],
    claims: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    price_meta: dict[str, Any],
    notes: list[str] | None = None,
) -> dict[str, Any]:
    by_id = {row.get("claim_id"): row for row in outcomes if row.get("claim_id")}
    grouped: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
    for claim in sorted(claims, key=lambda item: (_brief_date(item), item.get("claim_kind") or "")):
        kind = claim.get("claim_kind")
        if kind not in KIND_LABEL:
            continue
        row = by_id.get(claim.get("claim_id"))
        entry = {
            "claim_id": claim.get("claim_id"),
            "brief_date": _brief_date(claim),
            "kind": kind,
            "instrument": (claim.get("instrument") or {}).get("name"),
            "direction": claim.get("direction"),
            "level": claim.get("level"),
            "horizon": (claim.get("horizon") or {}).get("value"),
            "quote": claim.get("quote_text"),
            "status": (row or {}).get("status"),
            "verdict": verdict(row),
            "reason_code": (row or {}).get("reason_code"),
            "actual": (row or {}).get("close"),
            "gross": (row or {}).get("gross"),
            "exit_date": (row or {}).get("exit_date"),
            "text": describe(row or {}, claim),
            "needs_human_review": (claim.get("review") or {}).get("needs_human_review", False),
        }
        grouped.setdefault(kind, []).append(entry)

    summaries: dict[str, dict[str, int]] = {}
    graded_total = 0
    for kind, rows in grouped.items():
        graded = [row for row in rows if row["status"] == "GRADED"]
        summary = {
            "total": len(rows),
            "graded": len(graded),
            "hit": sum(1 for row in graded if (by_id.get(row["claim_id"]) or {}).get("hit") is True),
            "miss": sum(1 for row in graded if (by_id.get(row["claim_id"]) or {}).get("hit") is False),
            "pending": sum(1 for row in rows if row["status"] == "PENDING" or row["status"] is None),
            "not_evaluable": sum(1 for row in rows if row["status"] == "NOT_EVALUABLE"),
            "skipped": sum(1 for row in rows if row["status"] == "SKIPPED"),
        }
        summaries[kind] = summary
        graded_total += len(graded)

    return {
        "schema": "brief-scoreboard.v1",
        "date_kst": date_kst,
        "channel": channel,
        "briefs": briefs,
        "gates": gates,
        "summary": summaries,
        "graded_total": graded_total,
        "rows": {kind: rows for kind, rows in grouped.items()},
        "price": price_meta,
        "notes": notes or [],
    }


def summary_cards(report: dict[str, Any], *, max_cards: int = 5) -> list[dict[str, Any]]:
    """브리핑 하나 + 주장 종류 하나를 카드 한 장으로. 아이폰 폭에서 읽히는 길이로 줄인다."""
    grouped: "OrderedDict[tuple[str, str], list[dict]]" = OrderedDict()
    for kind in ("DIRECTIONAL", "CHECK"):
        for row in (report.get("rows") or {}).get(kind, []):
            grouped.setdefault((row["brief_date"], kind), []).append(row)

    cards: list[dict[str, Any]] = []
    for (brief_date, kind), rows in sorted(grouped.items(), key=lambda item: item[0][0], reverse=True):
        rows = sorted(rows, key=lambda row: row.get("horizon") or 0)
        if kind == "DIRECTIONAL":
            direction = {"UP": "상승", "DOWN": "하락", "FLAT": "보합"}.get(rows[0].get("direction"), "방향")
            instrument = rows[0].get("instrument")
            graded = [row for row in rows if row["status"] == "GRADED"]
            hits = [row for row in graded if row["verdict"] == "적중"]
            number = " · ".join(
                f"{SPOKEN_HORIZON.get(row.get('horizon'), str(row.get('horizon')) + '세션')} "
                f"{row.get('gross') * 100:+.2f}%"
                for row in graded
                if isinstance(row.get("gross"), (int, float))
            )
            if not graded:
                verdict = "대기"
                text = f"{instrument} {direction} — 장 마감 뒤 채점"
            else:
                verdict = "적중" if len(hits) == len(graded) else "빗나감" if not hits else "일부 적중"
                text = f"{instrument} {direction} — {number}"
        else:
            graded = [row for row in rows if row["status"] == "GRADED"]
            hits = [row for row in graded if row["verdict"] == "적중"]
            values = " · ".join(
                f"{row.get('instrument')} {_level(row['actual'])}"
                if isinstance(row.get("actual"), (int, float))
                else str(row.get("instrument"))
                for row in graded
            )
            if not graded:
                verdict = "대기"
                text = "기준값 — 아직 채점 전"
            else:
                verdict = f"{len(hits)}/{len(graded)} 방어"
                text = values
        cards.append({"date": brief_date, "tag": KIND_TAG[kind], "verdict": verdict, "text": text})

    # 같은 주장을 반복한 브리핑(기준값이 그대로인 날)은 최신 것만 남긴다.
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict[str, Any]] = []
    for card in cards:
        key = (card["tag"], card["verdict"], card["text"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(card)

    selected = unique[:max_cards]

    def is_good(card: dict[str, Any]) -> bool:
        verdict = card["verdict"]
        return verdict == "적중" or (verdict.endswith("방어") and not verdict.startswith("0/"))

    # 적중 사례가 화면에서 빠지지 않게 한다.
    if selected and not any(is_good(card) for card in selected):
        replacement = next((card for card in unique[max_cards:] if is_good(card)), None)
        if replacement is not None:
            selected[-1] = replacement
    return selected


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [f"# 브리핑 판단 채점표 — {report['date_kst']}", ""]

    gates = report.get("gates") or {}
    latest = gates.get("latest") or {}
    if latest:
        content = latest.get("content_status") or latest.get("status")
        line = f"검사: {latest.get('date')} 브리핑 본문 **{'통과' if content == 'PASS' else '걸림'}**"
        findings = [
            check
            for check in latest.get("checks", [])
            if check.get("status") in {"FAIL", "UNKNOWN"}
            and not check.get("optional")
            and check.get("rule") != "F04"
        ]
        if findings:
            line += " — " + " · ".join(f"{check['rule']} {check['message']}" for check in findings[:4])
        lines.append(line)
        house = [check for check in latest.get("checks", []) if check.get("rule") == "F04" and check.get("status") == "FAIL"]
        if house:
            lines.append(f"발행기: {house[0]['message']} (브리핑 본문과 별개 문제)")
    if report.get("price", {}).get("fetched_at"):
        sources = report["price"].get("sources") or [report["price"].get("source")]
        label = " · ".join(sources) if sources else "?"
        lines.append(f"시세: {label} 일봉 · {report['price'].get('fetched_at')} 조회(확정 종가만 채점)")
    sample = ", ".join(f"{KIND_LABEL[kind]} {value['total']}건" for kind, value in report["summary"].items())
    lines.append(f"표본: {sample} · 채점 완료 {report.get('graded_total', 0)}건")
    lines.append("")

    for kind in KIND_ORDER:
        rows = (report.get("rows") or {}).get(kind)
        if not rows:
            continue
        summary = report["summary"][kind]
        head = f"## {KIND_LABEL[kind]} ({kind})"
        if kind in {"CHECK", "DIRECTIONAL"}:
            head += f" — 채점 {summary['graded']} / 적중 {summary['hit']}"
        lines.append(head)
        by_brief: "OrderedDict[str, list[dict]]" = OrderedDict()
        for row in rows:
            by_brief.setdefault(row["brief_date"], []).append(row)
        for brief_date in sorted(by_brief, reverse=True):
            group = by_brief[brief_date]
            graded = [row for row in group if row["status"] == "GRADED"]
            hits = [row for row in graded if row.get("verdict") == "적중"]
            if graded:
                label = f"**{brief_date}** · {len(group)}건 중 {len(hits)}건 적중"
            else:
                label = f"**{brief_date}** · {len(group)}건"
            lines.append(label)
            for row in group:
                lines.append(f"  - {row['text']} → {row['verdict']}")
        lines.append("")

    notes = report.get("notes") or []
    if notes:
        lines.append("## 참고")
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")

    if report.get("graded_total", 0) < SAMPLE_LIMIT:
        lines.append(
            f"> 채점 완료 {report.get('graded_total', 0)}건은 표본 {SAMPLE_LIMIT}건 미만이라 "
            "비율을 성과로 부르지 않습니다. 미평가·대기는 0으로 바꾸지 않고 사유로 남깁니다."
        )
    return "\n".join(lines).rstrip() + "\n"


def render_voice(report: dict[str, Any], *, max_items: int = 2) -> str:
    """음성용 문장. 기호·규칙 코드를 읽지 않고, 실제 채점값만 한국어 문장으로 말한다."""
    lines: list[str] = []
    latest = (report.get("gates") or {}).get("latest") or {}
    fails = [
        check for check in latest.get("checks", []) if check.get("status") == "FAIL" and check.get("rule") != "F04"
    ]
    if fails:
        labels = [SPOKEN_RULE.get(check["rule"], "형식") for check in fails[:2]]
        lines.append(f"오늘 브리핑은 형식 검사에서 {'·'.join(labels)} 문제가 걸렸습니다.")
    elif latest:
        lines.append("오늘 브리핑은 형식 검사를 통과했습니다.")

    check = (report.get("summary") or {}).get("CHECK") or {}
    directional = (report.get("summary") or {}).get("DIRECTIONAL") or {}
    parts: list[str] = []
    if check.get("graded"):
        parts.append(f"기준값 방어 {check['graded']}건 가운데 {check['hit']}건")
    if directional.get("graded"):
        parts.append(f"방향 예측 {directional['graded']}건 가운데 {directional['hit']}건")
    if parts:
        lines.append("지난 브리핑 채점은 " + ", ".join(parts) + "이 맞았습니다.")

    pending = (directional.get("pending") or 0) + (check.get("pending") or 0)
    if pending:
        lines.append(f"아직 장이 열리지 않아 채점 전인 주장이 {pending}건 있습니다.")

    directional_rows = [
        row for row in (report.get("rows") or {}).get("DIRECTIONAL", []) if row["status"] == "GRADED"
    ]
    if directional_rows:
        newest = max(row["brief_date"] for row in directional_rows)
        same_brief = sorted(
            (row for row in directional_rows if row["brief_date"] == newest),
            key=lambda row: row.get("horizon") or 0,
        )
        direction = {"UP": "상승", "DOWN": "하락", "FLAT": "보합"}.get(same_brief[0].get("direction"), "방향")
        results = []
        for row in same_brief:
            word = HORIZON_SPOKEN.get(row.get("horizon"), f"{row.get('horizon')}세션 뒤")
            gross = row.get("gross")
            if isinstance(gross, (int, float)):
                results.append(f"{word} {abs(gross) * 100:.2f}퍼센트")
        hit_all = all(row["verdict"] == "적중" for row in same_brief)
        verdict = "맞았습니다" if hit_all else "빗나갔습니다" if all(row["verdict"] == "빗나감" for row in same_brief) else "일부만 맞았습니다"
        if results:
            lines.append(f"{_speak_date(newest)} 브리핑의 한국장 {direction} 예측은 " + ", ".join(results) + f"로 {verdict}.")

    check_rows = [row for row in (report.get("rows") or {}).get("CHECK", []) if row["status"] == "GRADED"]
    shown = 0
    for row in sorted(check_rows, key=lambda item: item["brief_date"], reverse=True):
        if shown >= max_items:
            break
        if directional_rows and row["brief_date"] == max(item["brief_date"] for item in directional_rows):
            continue
        level = row.get("level")
        actual = row.get("actual")
        if level is None or not isinstance(actual, (int, float)):
            continue
        what = "방어" if row.get("direction") == "AT_OR_ABOVE" else "이하 유지"
        verdict_word = {"적중": "맞았습니다", "빗나감": "빗나갔습니다"}.get(row["verdict"], "판정하지 못했습니다")
        lines.append(
            f"{_speak_date(row['brief_date'])} 브리핑의 {row.get('instrument')} {float(level):,.0f} {what}는 "
            f"{verdict_word}. 실제 종가는 {actual:,.0f}이었습니다."
        )
        shown += 1

    if not lines:
        lines.append("아직 가격으로 채점할 주장이 없어 채점표가 비어 있습니다.")
    return " ".join(lines)
