"""게이트 테스트. V6_STYLE.md의 산문 규칙과 실제로 났던 사고를 규칙으로 고정한다."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.extract import claims_from_price_row, parse_amount  # noqa: E402
from scoreboard.gate import resolve_profile, run_gate  # noqa: E402

PROFILES = REPO_ROOT / "tools" / "profiles"
SOURCE = {"kind": "BRIEF", "repo": "r", "path": "p.html", "commit_sha": "a" * 40, "channel": "morning-0600"}

GOOD_TXT = "안녕하세요. 11월 20일 오전 5시 30분 기준입니다. " + "시장 요약 문장입니다. " * 40
DEFAULT_SECTIONS = [
    "Overnight Snapshot",
    "Why It Moved",
    "AI · Semiconductor Check",
    "Cross Asset",
    "Korea Open Preview",
    "Scenario & Action",
    "Watch",
    "Today Checklist",
]


def brief_html(*, sections=None, conclusion=True, links=None, data_cut=True, extra=""):
    sections = sections or DEFAULT_SECTIONS
    pieces = []
    for title in sections:
        pieces.append(f"<section><div class='section-head'><h2>{title}</h2></div></section>")
        # 실제 브리핑처럼 결론 블록은 Watch 다음, Today Checklist 앞에 온다.
        if conclusion and title == "Watch":
            pieces.append("<div class='conclusion'><div class='eyebrow'>핵심 결론</div><p>요약.</p></div>")
    body = "".join(pieces)
    cut = "<p>DATA CUT · 2026-11-20 05:30 KST</p>" if data_cut else ""
    hrefs = "".join(f'<a href="{href}">x</a>' for href in (links or ["https://example.org/a"]))
    return f"<html><body><h2>미국은 기술주 반등에도 금리와 AI 수익화 리스크가 남아 있고 한국은 수급 재확인이 우선이라는 판단이다.</h2>{body}{cut}{hrefs}{extra}</body></html>"


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_brief(self, *, html: str, txt: str | None = GOOD_TXT, status: dict | None = None, name: str = "2026-11-20-0530") -> Path:
        path = self.tmp / f"{name}.html"
        path.write_text(html, encoding="utf-8")
        if txt is not None:
            path.with_suffix(".txt").write_text(txt, encoding="utf-8")
        if status is not None:
            (self.tmp / "status.json").write_text(json.dumps(status), encoding="utf-8")
        return path

    def check(self, report, rule):
        return next(check for check in report.checks if check.rule == rule)

    def test_clean_brief_passes(self):
        html = brief_html().replace("</body>", "<!--" + "padding " * 2000 + "--></body>")
        path = self.write_brief(
            html=html,
            status={"date_kst": "2026-11-20", "ready": True, "archive_html_path": "2026-11-20-0530.html"},
        )
        report = run_gate(path, PROFILES / "morning-0600-v2.json")
        blocking = [check.__dict__ for check in report.checks if check.status == "FAIL"]
        self.assertEqual(report.status, "PASS", blocking)

    def test_missing_section_fails(self):
        path = self.write_brief(html=brief_html(sections=["Overnight Snapshot", "Why It Moved", "Cross Asset"]))
        section = self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "S01")
        self.assertEqual(section.status, "FAIL")
        self.assertIn("Korea Open Preview", section.message)

    def test_section_order_drift_fails(self):
        path = self.write_brief(
            html=brief_html(
                sections=[
                    "Why It Moved",
                    "Overnight Snapshot",
                    "AI · Semiconductor Check",
                    "Cross Asset",
                    "Korea Open Preview",
                    "Scenario & Action",
                    "Watch",
                    "Today Checklist",
                ]
            )
        )
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "S01").status, "FAIL")

    def test_forbidden_string_fails(self):
        path = self.write_brief(html=brief_html(extra="<a href='http://localhost:8000/x'>local</a>"))
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "S02").status, "FAIL")

    def test_http_link_fails(self):
        path = self.write_brief(html=brief_html(links=["http://example.org/a", "https://ok.org/b"]))
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "L01").status, "FAIL")

    def test_missing_data_cut_fails(self):
        path = self.write_brief(html=brief_html(data_cut=False))
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "S03").status, "FAIL")

    def test_data_cut_in_the_future_fails(self):
        html = brief_html().replace("2026-11-20 05:30 KST", "2026-11-20 05:50 KST")
        path = self.write_brief(html=html)
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "S03").status, "FAIL")

    def test_stale_status_json_fails_and_is_housekeeping(self):
        html = brief_html().replace("</body>", "<!--" + "padding " * 2000 + "--></body>")
        path = self.write_brief(
            html=html,
            status={"date_kst": "2026-09-04", "ready": True, "archive_html_path": "old.html"},
        )
        report = run_gate(path, PROFILES / "morning-0600-v2.json")
        check = self.check(report, "F04")
        self.assertEqual(check.status, "FAIL")
        self.assertIn("2026-09-04", check.message)
        # 본문 판정은 발행기 위생 문제(F04)와 분리된다.
        self.assertEqual(report.status, "FAIL")
        self.assertEqual(report.content_status, "PASS")

    def test_past_brief_does_not_fail_on_channel_status_pointer(self):
        html = brief_html().replace("</body>", "<!--" + "padding " * 2000 + "--></body>")
        older = self.write_brief(
            html=html,
            name="2026-11-20-0530",
            status={"date_kst": "2026-11-21", "ready": True, "archive_html_path": "2026-11-21-0530.html"},
        )
        newer = self.write_brief(html=html, name="2026-11-21-0530")
        self.assertTrue(newer.exists())
        check = self.check(run_gate(older, PROFILES / "morning-0600-v2.json"), "F04")
        self.assertEqual(check.status, "PASS")
        self.assertIn("최신 브리핑", check.message)

    def test_txt_wrong_date_fails(self):
        path = self.write_brief(html=brief_html(), txt="11월 21일 오전 5시 30분 기준입니다. " + "문장. " * 80)
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "T01").status, "FAIL")

    def test_txt_time_mismatch_fails(self):
        path = self.write_brief(html=brief_html(), txt="11월 20일 오후 3시 10분 기준입니다. " + "문장. " * 80)
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "T02").status, "FAIL")

    def test_missing_txt_fails(self):
        path = self.write_brief(html=brief_html() + "x" * 20000, txt=None)
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "F02").status, "FAIL")

    def test_revenue_guarantee_wording_fails(self):
        path = self.write_brief(html=brief_html(extra="<p>수익 보장</p>"))
        self.assertEqual(self.check(run_gate(path, PROFILES / "morning-0600-v2.json"), "C01").status, "FAIL")

    def test_unknown_era_is_unknown_not_fail(self):
        self.assertIsNone(resolve_profile("2026-09-03", "morning-0600", PROFILES))
        self.assertEqual(resolve_profile("2026-11-20", "morning-0600", PROFILES).name, "morning-0600-v2.json")
        self.assertEqual(resolve_profile("2026-12-02", "morning-0600", PROFILES).name, "morning-0600-v3.json")
        # 마지막 시대는 to가 null이므로 그 뒤 날짜도 같은 양식으로 본다.
        self.assertEqual(resolve_profile("2027-03-01", "morning-0600", PROFILES).name, "morning-0600-v3.json")

    def test_korean_amount_parsing(self):
        self.assertEqual(parse_amount("19만5천원"), 195_000)
        self.assertEqual(parse_amount("115만원"), 1_150_000)
        self.assertEqual(parse_amount("1,335원"), 1_335)
        self.assertEqual(parse_amount("5,100"), 5_100)

    def test_price_row_extraction_handles_range(self):
        row = "KOSPI 4,800·4,900, Samsung Electronics 18만원, SK hynix 한국 본주 110만원, USD/KRW 1,340원을 지키는가."
        claims = claims_from_price_row(
            row, source=SOURCE, decision_at="2026-11-23T05:30:00+09:00", as_of="2026-11-23T05:30:00+09:00"
        )
        levels = {claim["instrument"]["name"]: claim["level"] for claim in claims}
        self.assertEqual(levels, {"KOSPI": "4800", "삼성전자": "180000", "SK하이닉스": "1100000", "USD/KRW": "1340"})
        kospi = next(claim for claim in claims if claim["instrument"]["name"] == "KOSPI")
        self.assertTrue(kospi["review"]["needs_human_review"])


if __name__ == "__main__":
    unittest.main()
