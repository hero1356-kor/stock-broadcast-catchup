"""채점 로직 테스트. 설계의 인수 조건을 하나씩 고정한다."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.prices import fixture_series  # noqa: E402
from scoreboard.score import grade_claim, latest_outcomes, summarise  # noqa: E402

SESSIONS = [
    {"date": "2026-11-19", "open": 100.0, "close": 100.0},
    {"date": "2026-11-20", "open": 90.0, "close": 88.0},
    {"date": "2026-11-23", "open": 89.0, "close": 95.0},
    {"date": "2026-11-24", "open": 96.0, "close": 97.0},
    {"date": "2026-11-25", "open": 97.0, "close": 99.0},
    {"date": "2026-11-26", "open": 99.0, "close": 101.0},
    {"date": "2026-11-27", "open": 101.0, "close": 103.0},
    {"date": "2026-11-30", "open": 103.0, "close": 104.0},
]


def claim(**overrides):
    base = {
        "schema_version": 1,
        "claim_id": "clm-0000000000000000",
        "source": {"kind": "BRIEF", "repo": "r", "path": "b.html", "commit_sha": "a" * 40, "channel": "morning-0600"},
        "decision_at": "2026-11-20T05:30:00+09:00",
        "as_of": "2026-11-20T05:28:00+09:00",
        "claim_kind": "CHECK",
        "instrument": {"market": "KRX", "symbol": "KOSPI", "name": "KOSPI", "yahoo_symbol": "^KS11"},
        "direction": "AT_OR_ABOVE",
        "level": "95",
        "measure": "SESSION_CLOSE_LEVEL",
        "entry": {"price_type": "SESSION_CLOSE", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
        "horizon": {"unit": "SESSION", "value": 1},
        "benchmark": None,
        "cost_bps": 0,
        "quote_text": "테스트 문장",
        "extractor": {"method": "rule", "version": "v1"},
    }
    base.update(overrides)
    return base


class ScoreTest(unittest.TestCase):
    def setUp(self):
        self.series = fixture_series("^KS11", SESSIONS)

    def test_check_grades_against_same_session_close(self):
        outcome = grade_claim(claim(level="90"), self.series, None)
        self.assertEqual(outcome["status"], "GRADED")
        self.assertEqual(outcome["exit_date"], "2026-11-20")
        self.assertFalse(outcome["hit"])  # 종가 88 < 90

    def test_check_at_or_below_flips_direction(self):
        outcome = grade_claim(claim(level="88", direction="AT_OR_BELOW"), self.series, None)
        self.assertTrue(outcome["hit"])

    def test_direction_uses_next_session_open(self):
        # 05:30 판단은 당일 개장 전이므로 당일 시가 진입이 허용된다.
        outcome = grade_claim(
            claim(
                claim_kind="DIRECTIONAL",
                direction="DOWN",
                level=None,
                measure="ENTRY_TO_EXIT",
                entry={"price_type": "NEXT_SESSION_OPEN", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
            ),
            self.series,
            None,
        )
        self.assertEqual(outcome["entry_date"], "2026-11-20")
        self.assertEqual(outcome["entry_price"], 90.0)
        self.assertEqual(outcome["exit_date"], "2026-11-20")
        self.assertAlmostEqual(outcome["gross"], 88.0 / 90.0 - 1, places=6)

    def test_after_close_decision_cannot_use_same_session_close(self):
        """장 마감 뒤 판단은 그날 종가 체결을 인정하지 않는다."""
        outcome = grade_claim(
            claim(
                claim_kind="DIRECTIONAL",
                direction="UP",
                level=None,
                measure="ENTRY_TO_EXIT",
                decision_at="2026-11-20T22:30:00+09:00",
                entry={"price_type": "NEXT_SESSION_OPEN", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
            ),
            self.series,
            None,
        )
        self.assertEqual(outcome["entry_date"], "2026-11-23")

    def test_missing_exit_bar_is_not_evaluable_not_zero(self):
        partial = fixture_series(
            "^KS11",
            [
                {"date": "2026-11-19", "open": 100.0, "close": 100.0},
                {"date": "2026-11-20", "open": 90.0, "close": None},
            ],
        )
        outcome = grade_claim(claim(level="90"), partial, None)
        self.assertEqual(outcome["status"], "NOT_EVALUABLE")
        self.assertEqual(outcome["reason_code"], "MISSING_BAR_EXIT")
        self.assertNotIn("gross", outcome)

    def test_horizon_not_reached_is_pending(self):
        outcome = grade_claim(
            claim(claim_kind="DIRECTIONAL", direction="UP", level=None, horizon={"unit": "SESSION", "value": 20}),
            self.series,
            None,
        )
        self.assertEqual(outcome["status"], "PENDING")
        self.assertEqual(outcome["reason_code"], "HORIZON_NOT_REACHED")

    def test_benchmark_excess_and_relative_hit(self):
        benchmark = fixture_series(
            "^KS200",
            [
                {"date": "2026-11-19", "open": 100.0, "close": 100.0},
                {"date": "2026-11-20", "open": 90.0, "close": 91.0},
            ],
        )
        outcome = grade_claim(
            claim(
                claim_kind="DIRECTIONAL",
                direction="RELATIVE_DOWN",
                level=None,
                measure="ENTRY_TO_EXIT",
                entry={"price_type": "NEXT_SESSION_OPEN", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
                benchmark={"symbol": "KOSPI200", "kind": "INDEX", "yahoo_symbol": "^KS200"},
            ),
            self.series,
            benchmark,
        )
        self.assertEqual(outcome["status"], "GRADED")
        self.assertAlmostEqual(outcome["excess_return"], (88 / 90 - 1) - (91 / 90 - 1), places=6)
        self.assertTrue(outcome["hit"])  # 상대적으로 더 하락

    def test_cost_bps_reduces_return(self):
        base = claim(
            claim_kind="DIRECTIONAL",
            direction="UP",
            level=None,
            measure="ENTRY_TO_EXIT",
            entry={"price_type": "NEXT_SESSION_OPEN", "session_rule": "SAME_SESSION_IF_BEFORE_OPEN", "price": None},
            horizon={"unit": "SESSION", "value": 5},
        )
        without = grade_claim(base, self.series, None)
        with_cost = grade_claim({**base, "cost_bps": 40}, self.series, None)
        self.assertAlmostEqual(without["gross"] - with_cost["gross"], 0.004, places=6)

    def test_deterministic_same_input_same_numbers(self):
        one = grade_claim(claim(level="90"), self.series, None)
        two = grade_claim(claim(level="90"), self.series, None)
        for key in ("exit_date", "close", "hit", "status"):
            self.assertEqual(one[key], two[key])

    def test_summary_keeps_kinds_separate(self):
        outcomes = [
            grade_claim(claim(level="90"), self.series, None),
            grade_claim(claim(claim_kind="ACTION", direction="NONE", level=None), self.series, None),
        ]
        summary = summarise(outcomes)
        self.assertEqual(summary["CHECK"]["GRADED"], 1)
        self.assertEqual(summary["ACTION"]["SKIPPED"], 1)

    def test_invalid_claim_is_rejected(self):
        broken = claim()
        broken.pop("decision_at")
        outcome = grade_claim(broken, fixture_series("^KS11", SESSIONS), None)
        self.assertEqual(outcome["status"], "NOT_EVALUABLE")
        self.assertEqual(outcome["reason_code"], "INVALID_CLAIM")

    def test_latest_outcomes_keeps_last_per_claim(self):
        first = grade_claim(claim(level="90"), self.series, None)
        pending = {**first, "status": "PENDING", "reason_code": "WAITING_FOR_SESSION"}
        merged = latest_outcomes([first, pending])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["status"], "PENDING")


if __name__ == "__main__":
    unittest.main()
