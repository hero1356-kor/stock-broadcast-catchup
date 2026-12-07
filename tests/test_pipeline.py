"""하루 순서 전체 테스트. 가짜 저장소에서 검사→추출→채점→반영을 끝까지 돌린다."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.inject import HTML_BEGIN, VOICE_ANCHOR  # noqa: E402
from scoreboard.pipeline import run_daily  # noqa: E402
from scoreboard.prices import fixture_series  # noqa: E402

V2_SECTIONS = [
    "Overnight Snapshot",
    "Why It Moved",
    "AI · Semiconductor Check",
    "Cross Asset",
    "Korea Open Preview",
    "Scenario & Action",
    "Watch",
    "Today Checklist",
]
V3_SECTIONS = [
    "상승 요인",
    "위험 요인",
    "01 Overnight Snapshot",
    "02 Why It Moved",
    "03 AI · Semiconductor Check",
    "04 Cross Asset",
    "05 Korea Open Preview",
    "06 Scenario & Action",
    "07 Watch",
    "08 Today Checklist",
]


def build_brief(day: str, clock: str, *, v3: bool, price_row: str | None, conclusion: str, cut_clock: str | None = None) -> str:
    sections = V3_SECTIONS if v3 else V2_SECTIONS
    pieces = []
    for title in sections:
        pieces.append(f'<section class="section"><div class="section-head"><h2>{title}</h2></div><p>본문.</p></section>')
        if title == "07 Watch" and v3:
            pieces.append(f'<div class="conclusion"><div class="label">핵심 결론</div><div class="text">{conclusion}</div></div>')
        if title == "Watch" and not v3:
            pieces.append(f'<div class="conclusion"><div class="label">핵심 결론</div><div class="text">{conclusion}</div></div>')
        if title in {"Today Checklist", "08 Today Checklist"} and price_row:
            pieces.append(f'<div class="check-row"><div class="label">가격 기준</div><p>{price_row}</p></div>')
    body = "".join(pieces)
    sources = '<section class="section"><div class="section-head"><h2>Sources</h2></div><p>출처.</p></section>'
    padding = "<!-- " + "padding " * 2200 + "-->"
    return (
        f"<html><body><div class=\"wrap\"><h1>시장 브리핑</h1>{body}{sources}"
        f"<p>DATA CUT · {day} {cut_clock or clock} KST</p>{padding}"
        '<footer class="footer"><div>MARKET BRIEF</div></footer></div></body></html>'
    )


TXT_TEMPLATE = "안녕하세요. {month}월 {day}일 오전 {hh}시 {mm}분 기준입니다. " + "시장 요약 문장입니다. " * 40


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.channel = self.root / "market-briefs" / "morning-0600"
        self.channel.mkdir(parents=True)
        (self.channel / "ready").mkdir()

        yesterday = "2026-12-01"
        (self.channel / f"{yesterday}-0530.html").write_text(
            build_brief(
                yesterday,
                "05:30",
                v3=False,
                price_row="KOSPI 5,200을 지키는가?",
                conclusion="한국장은 강한 반등 출발이 예상되지만 수급 확인이 우선이다.",
            ),
            encoding="utf-8",
        )
        (self.channel / f"{yesterday}-0530.txt").write_text(
            TXT_TEMPLATE.format(month=12, day=1, hh=5, mm=30), encoding="utf-8"
        )

        today = "2026-12-02"
        today_html = build_brief(
            today,
            "05:30",
            cut_clock="05:30",
            v3=True,
            price_row=None,
            conclusion="한국장은 우호적 출발 가능성이 높지만 확정 전 추격은 피한다.",
        )
        (self.channel / f"{today}-0530.html").write_text(today_html, encoding="utf-8")
        (self.channel / f"{today}-0530.txt").write_text(
            TXT_TEMPLATE.format(month=12, day=2, hh=5, mm=31), encoding="utf-8"
        )
        (self.channel / "latest.txt").write_text(TXT_TEMPLATE.format(month=12, day=2, hh=5, mm=31), encoding="utf-8")
        (self.channel / "ready" / f"{today}.txt").write_text("발행 원본", encoding="utf-8")
        (self.channel / "status.json").write_text(
            json.dumps({"date_kst": today, "ready": True, "archive_html_path": f"{today}-0530.html"}),
            encoding="utf-8",
        )

        self.series = {
            "^KS11": fixture_series(
                "^KS11",
                [
                    {"date": "2026-11-27", "open": 4915.0, "close": 4915.68},
                    {"date": "2026-11-30", "open": 5012.0, "close": 5221.17},
                    {"date": "2026-12-01", "open": 5250.0, "close": 5284.58},
                ],
            )
        }

    def tearDown(self):
        self._tmp.cleanup()

    def run_once(self):
        return run_daily(
            repo_root=self.root,
            date="2026-12-02",
            series=self.series,
            refresh_prices=False,
            inject=True,
        )

    def test_daily_creates_snapshots_outcomes_and_report(self):
        result = self.run_once()
        board = self.channel / "scoreboard"
        self.assertTrue((board / "claims" / "2026-12-01.json").exists())
        self.assertTrue((board / "claims" / "2026-12-02.json").exists())
        self.assertTrue((board / "outcomes.jsonl").exists())
        self.assertTrue((board / "scoreboard.md").exists())
        self.assertTrue((board / "scoreboard.json").exists())
        self.assertEqual(result["gate_content"], "PASS")
        report = json.loads((board / "scoreboard.json").read_text(encoding="utf-8"))
        self.assertEqual(report["summary"]["CHECK"]["graded"], 1)
        self.assertEqual(report["summary"]["CHECK"]["hit"], 1)  # 12-01 종가 5,284.58 ≥ 5,200
        self.assertEqual(report["summary"]["DIRECTIONAL"]["graded"], 1)  # 12-01 1세션 갭은 채점
        self.assertEqual(report["summary"]["DIRECTIONAL"]["pending"], 5)  # 12-02 3건 + 12-01 5·20세션

    def test_daily_injects_todays_brief_only_not_voice_text(self):
        self.run_once()
        html = (self.channel / "2026-12-02-0530.html").read_text(encoding="utf-8")
        self.assertEqual(html.count(HTML_BEGIN), 1)
        self.assertIn("10 판단 채점표", html)
        self.assertIn("<footer", html)
        voice = (self.channel / "2026-12-02-0530.txt").read_text(encoding="utf-8")
        self.assertNotIn(VOICE_ANCHOR, voice)  # 음성용 TXT에는 채점표를 붙이지 않는다
        self.assertIn("12월 2일 오전 5시 31분", voice)
        latest = (self.channel / "latest.txt").read_text(encoding="utf-8")
        self.assertNotIn(VOICE_ANCHOR, latest)

    def test_daily_strips_old_voice_scoreboard(self):
        stale = TXT_TEMPLATE.format(month=12, day=2, hh=5, mm=31) + "\n\n" + VOICE_ANCHOR + " 예전 채점표.\n"
        (self.channel / "2026-12-02-0530.txt").write_text(stale, encoding="utf-8")
        (self.channel / "latest.txt").write_text(stale, encoding="utf-8")
        self.run_once()
        for name in ("2026-12-02-0530.txt", "latest.txt"):
            text = (self.channel / name).read_text(encoding="utf-8")
            self.assertNotIn(VOICE_ANCHOR, text)
            self.assertIn("12월 2일 오전 5시 31분", text)

    def test_ready_copy_stays_pristine(self):
        self.run_once()
        self.assertEqual((self.channel / "ready" / "2026-12-02.txt").read_text(encoding="utf-8"), "발행 원본")

    def test_second_run_is_idempotent(self):
        self.run_once()
        first_html = (self.channel / "2026-12-02-0530.html").read_text(encoding="utf-8")
        first_claims = (self.channel / "scoreboard" / "claims" / "2026-12-02.json").read_text(encoding="utf-8")
        self.run_once()
        second_html = (self.channel / "2026-12-02-0530.html").read_text(encoding="utf-8")
        self.assertEqual(second_html.count(HTML_BEGIN), 1)
        self.assertIn("10 판단 채점표", second_html)
        self.assertEqual((self.channel / "scoreboard" / "claims" / "2026-12-02.json").read_text(encoding="utf-8"), first_claims)
        # 채점표 블록의 뼈대는 두 번째 실행에서도 그대로다.
        self.assertEqual(first_html.count("<h2>"), second_html.count("<h2>"))

    def test_gate_failure_is_recorded_but_content_verdict_stays_separate(self):
        (self.channel / "status.json").write_text(json.dumps({"date_kst": "2026-09-04", "ready": True}), encoding="utf-8")
        result = self.run_once()
        self.assertEqual(result["gate"], "FAIL")
        self.assertEqual(result["gate_content"], "PASS")
        self.assertTrue(any("status.json" in note for note in result["notes"]))

    def test_missing_today_brief_skips_injection(self):
        (self.channel / "2026-12-02-0530.html").unlink()
        (self.channel / "2026-12-02-0530.txt").unlink()
        result = run_daily(repo_root=self.root, date="2026-12-02", series=self.series, inject=True)
        self.assertIsNone(result["brief"])
        self.assertEqual(result["injected"], [])
        self.assertTrue(any("아직 없어" in note for note in result["notes"]))

    def test_price_error_marks_not_evaluable_without_crashing(self):
        result = run_daily(
            repo_root=self.root,
            date="2026-12-02",
            series={},
            refresh_prices=False,
            inject=False,
        )
        self.assertEqual(result["summary"]["CHECK"]["not_evaluable"], 1)
        self.assertEqual(result["summary"]["DIRECTIONAL"]["not_evaluable"], 6)


if __name__ == "__main__":
    unittest.main()
