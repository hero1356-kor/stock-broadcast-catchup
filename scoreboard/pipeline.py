"""하루 한 번 도는 순서: 검사 → 주장 추출 → 사후 채점 → 채점표 반영.

    python3 tools/brief_scoreboard.py daily

1. 오늘(기본: KST 오늘) 브리핑을 찾는다.
2. 최근 구간의 브리핑을 게이트로 검사한다(네트워크 없음).
3. 아직 스냅샷이 없는 브리핑에서 주장을 추출해 불변 파일로 남긴다(기존 파일은 건드리지 않는다).
4. 모든 주장을 실제 일봉으로 채점해 outcomes.jsonl에 append한다(미평가는 이유와 함께).
5. scoreboard.json·scoreboard.md를 다시 만들고, 오늘 브리핑 HTML과 음성용 TXT에 채점표를 붙인다.

이 순서는 '업로드된 브리핑을 검사하고, 지난 판단을 채점해, 사용자가 여는 파일에 반영한다'는
요구를 그대로 옮긴 것이다. 오늘 브리핑이 아직 없으면 채점표를 붙이지 않고 조용히 끝난다.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from . import extract as extract_mod
    from . import gate as gate_mod
    from . import inject as inject_mod
    from . import report as report_mod
    from . import score as score_mod
except ImportError:  # 스크립트 실행
    import extract as extract_mod  # type: ignore
    import gate as gate_mod  # type: ignore
    import inject as inject_mod  # type: ignore
    import report as report_mod  # type: ignore
    import score as score_mod  # type: ignore

KST = timezone(timedelta(hours=9))
CHANNEL = "morning-0600"
WINDOW_DAYS = 14
GATE_HISTORY = 7
BRIEF_NAME = r"^\d{4}-\d{2}-\d{2}-\d{4}$"


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d")


def _brief_files(channel_dir: Path) -> list[Path]:
    import re

    pattern = re.compile(BRIEF_NAME)
    files = [path for path in channel_dir.glob("*.html") if pattern.match(path.stem)]
    return sorted(files, key=lambda path: path.stem)


def _git_head(repo_root: Path, path: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%H", "--", str(path)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        sha = result.stdout.strip()
        return sha if len(sha) == 40 else "0" * 40
    except Exception:
        return "0" * 40


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def run_daily(
    *,
    repo_root: Path,
    channel: str = CHANNEL,
    date: str | None = None,
    since: str | None = None,
    refresh_prices: bool = True,
    inject: bool = True,
    force_claims: bool = False,
    gate_history: int = GATE_HISTORY,
    dry_run: bool = False,
    series: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """series를 주면 시세를 받지 않고 그 값을 쓴다(테스트·재현용)."""
    repo_root = Path(repo_root).resolve()
    channel_dir = repo_root / "market-briefs" / channel
    board_dir = channel_dir / "scoreboard"
    claims_dir = board_dir / "claims"
    gate_dir = board_dir / "gate"
    prices_dir = board_dir / "prices"
    today = date or today_kst()
    window_start = since or (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=WINDOW_DAYS - 1)).strftime("%Y-%m-%d")

    if not channel_dir.exists():
        raise FileNotFoundError(f"브리핑 폴더가 없습니다: {channel_dir}")

    files = _brief_files(channel_dir)
    if not files:
        raise FileNotFoundError(f"브리핑 HTML이 없습니다: {channel_dir}")

    # 1. 오늘 브리핑 (없으면 붙이지 않는다)
    todays = [path for path in files if gate_mod.brief_day(path) == today]
    today_brief = todays[-1] if todays else None

    # 2. 게이트: 최근 게이트 이력만 본다(비용이 들지 않지만 화면에 다 필요하지도 않다).
    window = [path for path in files if gate_mod.brief_day(path) >= window_start]
    gate_targets = window[-gate_history:] if window else files[-gate_history:]
    gates: dict[str, Any] = {}
    for path in gate_targets:
        profile = gate_mod.resolve_profile(gate_mod.brief_day(path), channel)
        if profile is None:
            gates[gate_mod.brief_day(path)] = {
                "date": gate_mod.brief_day(path),
                "status": "UNKNOWN",
                "content_status": "UNKNOWN",
                "checks": [{"rule": "F00", "status": "UNKNOWN", "message": "이 날짜에 등록된 양식 프로필이 없음"}],
            }
            continue
        result = gate_mod.run_gate(path, profile).to_dict()
        result["date"] = gate_mod.brief_day(path)
        result["file"] = path.name
        gates[result["date"]] = result
        if not dry_run:
            gate_dir.mkdir(parents=True, exist_ok=True)
            (gate_dir / f"{result['date']}.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
            )

    # 3. 주장 추출(스냅샷은 불변. 기존 파일은 --force 없이는 그대로 둔다)
    created: list[str] = []
    if not dry_run:
        claims_dir.mkdir(parents=True, exist_ok=True)
    for path in window:
        target = claims_dir / f"{gate_mod.brief_day(path)}.json"
        if target.exists() and not force_claims:
            continue
        payload = extract_mod.extract(path, repo_root=repo_root, commit_sha=_git_head(repo_root, path))
        created.append(target.name)
        if not dry_run:
            target.write_text(json.dumps(payload["claims"], ensure_ascii=False, indent=1), encoding="utf-8")

    claims = score_mod.load_claims(score_mod.claim_files(claims_dir)) if claims_dir.exists() else []
    if not claims:  # 스냅샷이 하나도 없으면 이번 실행분만 메모리에서 쓴다.
        claims = [claim for path in window for claim in extract_mod.extract(path, repo_root=repo_root)["claims"]]

    # 4. 채점
    if series is not None:
        prices_series, price_errors = series, {}
    else:
        prices_series, price_errors = score_mod.load_series(claims, prices_dir, refresh=refresh_prices)
    outcomes = score_mod.run(claims, prices_dir, series=prices_series)
    outcomes_path = board_dir / "outcomes.jsonl"
    if not dry_run:
        with outcomes_path.open("a", encoding="utf-8") as file:
            for row in outcomes:
                file.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    history = score_mod.latest_outcomes(_read_jsonl(outcomes_path) + outcomes)

    fetched = sorted({series.fetched_at for series in prices_series.values()})
    price_meta = {
        "source": next((series.source for series in prices_series.values()), None),
        "sources": sorted({series.source for series in prices_series.values()}),
        "fetched_at": fetched[-1] if fetched else None,
        "symbols": sorted(prices_series),
        "errors": price_errors,
    }

    notes = _notes(claims=claims, window=window, today_brief=today_brief, gates=gates, price_errors=price_errors)
    latest_gate = dict(gates[today]) if today in gates else {}
    if latest_gate:
        latest_gate["date"] = today
    report = report_mod.build(
        date_kst=today,
        channel=channel,
        briefs=[
            {"date": gate_mod.brief_day(path), "file": path.name, "txt": path.with_suffix(".txt").exists()}
            for path in window
        ],
        gates={"latest": latest_gate, "history": {day: {"status": payload.get("status"), "content_status": payload.get("content_status")} for day, payload in gates.items()}},
        claims=claims,
        outcomes=history,
        price_meta=price_meta,
        notes=notes,
    )

    if not dry_run:
        board_dir.mkdir(parents=True, exist_ok=True)
        (board_dir / "scoreboard.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        (board_dir / "scoreboard.md").write_text(report_mod.render_markdown(report), encoding="utf-8")

    # 5. 사용자가 여는 파일에 반영
    injected: list[str] = []
    if inject and today_brief is not None:
        html_block = inject_mod.render_html_block(report, generated_at=datetime.now(KST).strftime("%Y-%m-%d %H:%M"))
        voice_block = inject_mod.render_voice_block(report, generated_at=datetime.now(KST).strftime("%Y-%m-%d %H:%M"))
        if not dry_run:
            if inject_mod.inject_html(today_brief, html_block):
                injected.append(str(today_brief.relative_to(repo_root)))
            txt = today_brief.with_suffix(".txt")
            if txt.exists() and inject_mod.inject_txt(txt, voice_block):
                injected.append(str(txt.relative_to(repo_root)))
            latest = channel_dir / "latest.txt"
            if latest.exists() and inject_mod.inject_txt(latest, voice_block):
                injected.append(str(latest.relative_to(repo_root)))

    return {
        "date_kst": today,
        "brief": str(today_brief.relative_to(repo_root)) if today_brief else None,
        "gate": latest_gate.get("status"),
        "gate_content": latest_gate.get("content_status"),
        "claims_created": created,
        "claims_total": len(claims),
        "outcomes": len(outcomes),
        "summary": report["summary"],
        "injected": injected,
        "notes": notes,
        "price_errors": price_errors,
        "report_path": str((board_dir / "scoreboard.md").relative_to(repo_root)),
    }


def _notes(
    *,
    claims: list[dict[str, Any]],
    window: list[Path],
    today_brief: Path | None,
    gates: dict[str, Any],
    price_errors: dict[str, str],
) -> list[str]:
    notes: list[str] = []
    days = {gate_mod.brief_day(path) for path in window}
    with_claims = {
        "-".join(((claim.get("source") or {}).get("path") or "").split("/")[-1].split("-")[:3]) for claim in claims
    }
    silent = sorted(day for day in days if day not in with_claims)
    if silent:
        notes.append(
            "가격으로 채점할 주장이 추출되지 않은 브리핑: "
            + ", ".join(silent)
            + " — 이 날짜들에는 '가격 기준' 행이 없고, 핵심 결론도 방향 단정이 아니라 조건·확인 지침이라 "
            "억지로 주장으로 바꾸지 않았습니다."
        )
    if today_brief is None:
        notes.append("오늘 날짜의 브리핑이 아직 없어 채점표를 붙이지 않았습니다(채점·검사는 갱신).")
    stale = [
        day
        for day, payload in gates.items()
        if any(check.get("rule") == "F04" and check.get("status") == "FAIL" for check in payload.get("checks", []))
    ]
    if stale:
        status_path = (window[-1].parent if window else Path(".")) / "status.json"
        try:
            stale_day = json.loads(status_path.read_text(encoding="utf-8")).get("date_kst")
        except Exception:
            stale_day = None
        notes.append(
            f"status.json의 date_kst가 {stale_day or '알 수 없음'}에 멈춰 있습니다(발행기 쪽 갱신 누락). "
            "브리핑 본문 판정과 분리해 표시합니다."
        )
    if price_errors:
        notes.append("시세를 받지 못한 심볼: " + ", ".join(sorted(price_errors)) + " — 해당 주장은 미평가로 남겼습니다.")
    return notes
