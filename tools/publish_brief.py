"""아침 브리핑 검증·채점·단일 커밋 발행·GitHub Pages 배포 확인 도구.

사용 예:
    python3 tools/publish_brief.py --date 2026-12-04 --hhmm 0530 --market-state closed
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9))
REPO_SLUG = "hero1356-kor/stock-broadcast-catchup"
PAGES_BASE = f"https://hero1356-kor.github.io/stock-broadcast-catchup"


def run(cmd: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=check)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=datetime.now(KST).strftime("%Y-%m-%d"))
    parser.add_argument("--hhmm", default="0530")
    parser.add_argument("--market-state", default="open")
    parser.add_argument("--no-push", action="store_true")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    channel_dir = repo_root / "market-briefs" / "morning-0600"
    stem = f"{args.date}-{args.hhmm}"
    html_path = channel_dir / f"{stem}.html"
    txt_path = channel_dir / f"{stem}.txt"

    if not html_path.exists() or not txt_path.exists():
        raise SystemExit(f"missing brief files: {html_path} / {txt_path}")

    txt_body = txt_path.read_text(encoding="utf-8").strip()
    txt_len = len(txt_body)
    if txt_len < 380:
        raise SystemExit(f"voice txt too short ({txt_len} chars)")

    # 1. latest.txt 및 ready/YYYY-MM-DD.txt 동기화
    (channel_dir / "latest.txt").write_text(txt_body + "\n", encoding="utf-8")
    ready_dir = channel_dir / "ready"
    ready_dir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(KST).isoformat(timespec="seconds")
    (ready_dir / f"{args.date}.txt").write_text(
        "\n".join(
            [
                args.date,
                "READY",
                f"HTML: market-briefs/morning-0600/{stem}.html",
                f"VOICE: market-briefs/morning-0600/{stem}.txt",
                "LATEST: market-briefs/morning-0600/latest.txt",
                f"DATA_CUT: {args.date} {args.hhmm[:2]}:{args.hhmm[2:]} KST",
                "",
            ]
        ),
        encoding="utf-8",
    )

    # 2. status.json 갱신
    pages_html_url = f"{PAGES_BASE}/market-briefs/morning-0600/{stem}.html"
    pages_txt_url = f"{PAGES_BASE}/market-briefs/morning-0600/{stem}.txt"
    status_obj: dict[str, Any] = {
        "schema_version": 1,
        "date_kst": args.date,
        "ready": True,
        "generated_at_kst": now_iso,
        "data_cutoff_kst": f"{args.date}T{args.hhmm[:2]}:{args.hhmm[2:]}:00+09:00",
        "market_state": args.market_state,
        "txt_url": pages_txt_url,
        "html_url": pages_html_url,
        "archive_txt_path": f"market-briefs/morning-0600/{stem}.txt",
        "archive_html_path": f"market-briefs/morning-0600/{stem}.html",
        "message": "ok",
    }
    (channel_dir / "status.json").write_text(
        json.dumps(status_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 3. 게이트 검사 + 채점표 삽입
    sb_res = run(["python3", "tools/brief_scoreboard.py", "daily", "--date", args.date, "--json"], cwd=repo_root)
    sb_data = json.loads(sb_res.stdout)
    if sb_data.get("gate_content") != "PASS":
        raise SystemExit(f"gate_content failed: {sb_data.get('gate_content')} / notes={sb_data.get('notes')}")

    # latest.txt를 채점표가 붙은 txt와 다시 동기화
    updated_txt = txt_path.read_text(encoding="utf-8").strip()
    (channel_dir / "latest.txt").write_text(updated_txt + "\n", encoding="utf-8")

    result: dict[str, Any] = {
        "ok": True,
        "date_kst": args.date,
        "html_path": str(html_path.relative_to(repo_root)),
        "txt_path": str(txt_path.relative_to(repo_root)),
        "txt_chars": len(updated_txt),
        "gate_content": sb_data.get("gate_content"),
        "pages_url": pages_html_url,
        "pushed": False,
        "pages_status": "skipped",
    }

    if args.no_push:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    # 4. 단일 원자적 커밋 및 푸시
    status_porcelain = run(["git", "status", "--porcelain", "--", "market-briefs/morning-0600"], cwd=repo_root).stdout.strip()
    if status_porcelain:
        run(["git", "add", "market-briefs/morning-0600"], cwd=repo_root)
        run(["git", "commit", "-m", f"Morning brief {args.date} ({args.hhmm})"], cwd=repo_root)
        run(["git", "push", "origin", "main"], cwd=repo_root)
        result["pushed"] = True

    head_sha = run(["git", "rev-parse", "HEAD"], cwd=repo_root).stdout.strip()
    result["commit_sha"] = head_sha

    # 5. GitHub Pages 배포 확인 (최대 90초 대기)
    pages_status = "unknown"
    for _ in range(18):
        time.sleep(5)
        gh_res = run(
            [
                "gh",
                "run",
                "list",
                "-R",
                REPO_SLUG,
                "--workflow",
                "pages build and deployment",
                "--limit",
                "3",
                "--json",
                "status,conclusion,headSha,url",
            ],
            cwd=repo_root,
            check=False,
        )
        if gh_res.returncode == 0 and gh_res.stdout.strip():
            runs = json.loads(gh_res.stdout)
            matched = [r for r in runs if r.get("headSha") == head_sha]
            if matched:
                r = matched[0]
                if r.get("status") == "completed":
                    pages_status = r.get("conclusion") or "completed"
                    result["pages_run_url"] = r.get("url")
                    break
                pages_status = r.get("status")
    result["pages_status"] = pages_status
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
