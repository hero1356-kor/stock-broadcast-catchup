#!/usr/bin/env python3
"""브리핑 게이트 · 판단 채점표 명령줄.

    python3 tools/brief_scoreboard.py daily                 # 하루 한 번 도는 전체 순서
    python3 tools/brief_scoreboard.py gate <brief.html>      # 발행 검사만 (0 통과 / 1 실패 / 2 미확인)
    python3 tools/brief_scoreboard.py extract <brief.html>   # 판단 스냅샷만
    python3 tools/brief_scoreboard.py render                 # 저장된 결과로 표만 다시 만들기
    python3 tools/brief_scoreboard.py strip <brief.html>     # 붙인 채점표를 떼어 원본으로

표준 라이브러리만 쓴다. 테스트: python3 -m unittest discover -s tests
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard import extract as extract_mod  # noqa: E402
from scoreboard import gate as gate_mod  # noqa: E402
from scoreboard import inject as inject_mod  # noqa: E402
from scoreboard import pipeline, report as report_mod  # noqa: E402

BOARD = Path("market-briefs/morning-0600/scoreboard")


def cmd_daily(args: argparse.Namespace) -> int:
    result = pipeline.run_daily(
        repo_root=REPO_ROOT,
        channel=args.channel,
        date=args.date,
        since=args.since,
        refresh_prices=not args.no_price_refresh,
        inject=not args.no_inject,
        force_claims=args.force_claims,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"{result['date_kst']} 채점 완료 — 브리핑 {result['brief'] or '없음'}")
        print(f"  게이트: {result['gate']} (본문 {result['gate_content']})")
        for kind, summary in result["summary"].items():
            print(
                f"  {kind:12} 총 {summary['total']:2} · 채점 {summary['graded']:2} "
                f"· 적중 {summary['hit']:2} · 빗나감 {summary['miss']:2} "
                f"· 대기 {summary['pending']:2} · 미평가 {summary['not_evaluable']:2}"
            )
        print(f"  새 스냅샷 {len(result['claims_created'])}건 · 반영 {len(result['injected'])}개 파일")
        for path in result["injected"]:
            print(f"    + {path}")
        for note in result["notes"]:
            print(f"  · {note}")
        print(f"  표: {result['report_path']}")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    profile = args.profile or gate_mod.resolve_profile(gate_mod.brief_day(args.brief), args.channel)
    if profile is None:
        print(f"UNKNOWN F00 이 날짜에 등록된 양식 프로필이 없음: {gate_mod.brief_day(args.brief)}")
        return 2
    result = gate_mod.run_gate(args.brief, profile, check_links_live=args.check_links).to_dict()
    result["date"] = gate_mod.brief_day(args.brief)
    result["file"] = args.brief.name
    for check in result["checks"]:
        print(f"{check['status']:7} {check['rule']}  {check['message']}")
    print(f"==> {result['status']} (본문 {result['content_status']})")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"PASS": 0, "FAIL": 1}.get(result["status"], 2)


def cmd_extract(args: argparse.Namespace) -> int:
    payload = extract_mod.extract(args.brief, repo_root=REPO_ROOT)
    target = args.out or (REPO_ROOT / BOARD / "claims" / f"{gate_mod.brief_day(args.brief)}.json")
    print(json.dumps(payload["claims"], ensure_ascii=False, indent=1))
    if args.write:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload["claims"], ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"-> {target}", file=sys.stderr)
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    board = REPO_ROOT / BOARD
    payload = json.loads((board / "scoreboard.json").read_text(encoding="utf-8"))
    print(report_mod.render_markdown(payload))
    if args.write:
        (board / "scoreboard.md").write_text(report_mod.render_markdown(payload), encoding="utf-8")
    return 0


def cmd_strip(args: argparse.Namespace) -> int:
    changed = []
    if inject_mod.strip_html(args.brief):
        changed.append(str(args.brief))
    if args.with_txt:
        txt = args.brief.with_suffix(".txt")
        if txt.exists() and inject_mod.strip_txt(txt):
            changed.append(str(txt))
    print("되돌림: " + (", ".join(changed) if changed else "변경 없음"))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="브리핑 검사·사후 채점")
    sub = parser.add_subparsers(dest="command", required=True)

    daily = sub.add_parser("daily", help="검사 → 추출 → 채점 → 채점표 반영")
    daily.add_argument("--channel", default=pipeline.CHANNEL)
    daily.add_argument("--date", default=None, help="기준 날짜(KST). 기본: 오늘")
    daily.add_argument("--since", default=None, help="주장 추출 구간 시작일. 기본: 14일 전")
    daily.add_argument("--no-inject", action="store_true", help="브리핑 파일에는 쓰지 않고 결과만 갱신")
    daily.add_argument("--no-price-refresh", action="store_true", help="시세 캐시를 그대로 쓴다")
    daily.add_argument("--force-claims", action="store_true", help="이미 있는 스냅샷도 다시 만든다")
    daily.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 계산만")
    daily.add_argument("--json", action="store_true")
    daily.set_defaults(func=cmd_daily)

    gate = sub.add_parser("gate", help="브리핑 하나 검사")
    gate.add_argument("brief", type=Path)
    gate.add_argument("--channel", default=pipeline.CHANNEL)
    gate.add_argument("--profile", type=Path, default=None)
    gate.add_argument("--check-links", action="store_true")
    gate.add_argument("--json-out", type=Path, default=None)
    gate.set_defaults(func=cmd_gate)

    extract = sub.add_parser("extract", help="브리핑 하나에서 판단 스냅샷 추출")
    extract.add_argument("brief", type=Path)
    extract.add_argument("--out", type=Path, default=None)
    extract.add_argument("--write", action="store_true")
    extract.set_defaults(func=cmd_extract)

    render = sub.add_parser("render", help="저장된 scoreboard.json으로 표 다시 만들기")
    render.add_argument("--write", action="store_true")
    render.set_defaults(func=cmd_render)

    strip = sub.add_parser("strip", help="붙인 채점표 떼기")
    strip.add_argument("brief", type=Path)
    strip.add_argument("--with-txt", action="store_true")
    strip.set_defaults(func=cmd_strip)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
