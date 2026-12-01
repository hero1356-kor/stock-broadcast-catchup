"""채점표 주입 테스트. 기존 브리핑 내용은 그대로 두고, 중복 없이 붙였다 뗄 수 있어야 한다."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.inject import (  # noqa: E402
    HTML_BEGIN,
    HTML_END,
    InjectionError,
    VOICE_ANCHOR,
    inject_html,
    inject_txt,
    render_html_block,
    render_voice_block,
    strip_html,
    strip_txt,
)

REPORT = {
    "date_kst": "2026-12-02",
    "graded_total": 18,
    "gates": {
        "latest": {
            "date": "2026-12-02",
            "status": "FAIL",
            "content_status": "FAIL",
            "checks": [
                {"rule": "S03", "status": "FAIL", "message": "DATA CUT 메타데이터 없음"},
                {"rule": "F04", "status": "FAIL", "message": "status.json이 최신 브리핑이 아님"},
            ],
        }
    },
    "summary": {
        "CHECK": {"total": 16, "graded": 16, "hit": 1, "miss": 15, "pending": 0, "not_evaluable": 0, "skipped": 0},
        "DIRECTIONAL": {"total": 6, "graded": 2, "hit": 2, "miss": 0, "pending": 4, "not_evaluable": 0, "skipped": 0},
    },
    "rows": {
        "DIRECTIONAL": [
            {
                "claim_id": "a",
                "brief_date": "2026-11-24",
                "kind": "DIRECTIONAL",
                "status": "GRADED",
                "verdict": "적중",
                "text": "KOSPI 상승 5세션 · 실제 +6.99%",
                "exit_date": "2026-11-30",
            },
            {
                "claim_id": "b",
                "brief_date": "2026-12-02",
                "kind": "DIRECTIONAL",
                "status": "PENDING",
                "verdict": "대기·세션 미개장",
                "text": "KOSPI 상승 1세션",
                "exit_date": None,
            },
        ],
        "CHECK": [
            {
                "claim_id": "c",
                "brief_date": "2026-11-20",
                "kind": "CHECK",
                "status": "GRADED",
                "verdict": "빗나감",
                "text": "KOSPI ≥ 5,100 · 실제 4,869.96 (-4.51%)",
                "exit_date": "2026-11-20",
            }
        ],
    },
}

HTML = """<html><body><div class="wrap">
<section class="section" id="sources"><h2>Sources</h2><p>끝.</p></section>
<footer class="footer"><div>2026-12-02 05:31 KST</div></footer>
</div></body></html>"""

TXT = "안녕하세요. 12월 2일 오전 5시 31분 기준입니다. 시장 요약입니다."


class InjectTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.html = self.tmp / "2026-12-02-0530.html"
        self.html.write_text(HTML, encoding="utf-8")
        self.txt = self.tmp / "2026-12-02-0530.txt"
        self.txt.write_text(TXT, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_html_block_goes_before_footer_and_keeps_original_text(self):
        block = render_html_block(REPORT, generated_at="2026-12-02 05:56")
        self.assertTrue(inject_html(self.html, block))
        written = self.html.read_text(encoding="utf-8")
        self.assertIn(HTML_BEGIN, written)
        self.assertIn(HTML_END, written)
        self.assertLess(written.index("10 판단 채점표"), written.index("<footer"))
        self.assertIn("Sources", written)
        self.assertIn("2026-12-02 05:31 KST", written)

    def test_html_injection_is_idempotent(self):
        block = render_html_block(REPORT, generated_at="2026-12-02 05:56")
        inject_html(self.html, block)
        first = self.html.read_text(encoding="utf-8")
        self.assertFalse(inject_html(self.html, block))
        second = self.html.read_text(encoding="utf-8")
        self.assertEqual(first, second)
        self.assertEqual(second.count(HTML_BEGIN), 1)

    def test_html_block_is_replaced_not_appended(self):
        inject_html(self.html, render_html_block(REPORT, generated_at="2026-12-02 05:56"))
        updated = dict(REPORT)
        updated["graded_total"] = 99
        inject_html(self.html, render_html_block(updated, generated_at="2026-12-03 05:56"))
        written = self.html.read_text(encoding="utf-8")
        self.assertEqual(written.count(HTML_BEGIN), 1)
        self.assertIn("채점 완료 99건", written)
        self.assertNotIn("채점 완료 18건", written)

    def test_strip_html_restores_original(self):
        inject_html(self.html, render_html_block(REPORT, generated_at="2026-12-02 05:56"))
        self.assertTrue(strip_html(self.html))
        self.assertEqual(self.html.read_text(encoding="utf-8").strip(), HTML.strip())

    def test_injection_refuses_unknown_structure(self):
        broken = self.tmp / "broken.html"
        broken.write_text("<html><p>조각</p>", encoding="utf-8")
        with self.assertRaises(InjectionError):
            inject_html(broken, render_html_block(REPORT, generated_at="2026-12-02 05:56"))
        self.assertEqual(broken.read_text(encoding="utf-8"), "<html><p>조각</p>")

    def test_txt_appends_once_and_strips(self):
        block = render_voice_block(REPORT, generated_at="2026-12-02 05:56")
        self.assertTrue(inject_txt(self.txt, block))
        first = self.txt.read_text(encoding="utf-8")
        self.assertIn(VOICE_ANCHOR, first)
        self.assertTrue(first.startswith(TXT))
        inject_txt(self.txt, render_voice_block(REPORT, generated_at="2026-12-03 05:56"))
        self.assertEqual(self.txt.read_text(encoding="utf-8").count(VOICE_ANCHOR), 1)
        self.assertTrue(strip_txt(self.txt))
        self.assertEqual(self.txt.read_text(encoding="utf-8").strip(), TXT)

    def test_voice_block_speaks_real_numbers_only(self):
        text = render_voice_block(REPORT, generated_at="2026-12-02 05:56")
        self.assertIn("기준값 방어 16건 가운데 1건", text)
        self.assertIn("방향 예측 2건 가운데 2건", text)
        self.assertIn("기준 시각 표기", text)  # 규칙 코드 대신 사람이 아는 말로
        for symbol in ("S03", "F04", "≥", "≤"):
            self.assertNotIn(symbol, text)
        self.assertNotIn("TODO", text)


if __name__ == "__main__":
    unittest.main()
