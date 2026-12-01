"""시세 소스 테스트. 네트워크 없이 응답 형식과 라우팅 규칙만 고정한다."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.prices import NAVER_SYMBOLS, NaverDailySource, PriceRouter  # noqa: E402

RAW = """
 [['날짜', '시가', '고가', '저가', '종가', '거래량', '외국인소진율'],
[ "20261201", 5275.4, 5393.06, 5220.55, 5284.58, 195695, 0.0],
[ "20261202", 5284.0, 5300.0, 5200.0, 5250.5, 190000, 0.0]]
"""


class NaverSourceTest(unittest.TestCase):
    def test_parse_rows_reads_date_and_prices(self):
        bars = NaverDailySource.parse_rows(RAW)
        self.assertEqual([bar.date for bar in bars], ["2026-12-01", "2026-12-02"])
        self.assertEqual(bars[0].close, 5284.58)
        self.assertEqual(bars[1].open, 5284.0)

    def test_parse_rows_ignores_header_and_empty(self):
        self.assertEqual(NaverDailySource.parse_rows("[['날짜','시가']]"), [])
        self.assertEqual(NaverDailySource.parse_rows(""), [])

    def test_only_indices_use_naver(self):
        # 개별 종목은 브리핑이 인용한 종가와 맞는 Yahoo를 쓴다(한 심볼을 두 소스로 섞지 않는다).
        self.assertEqual(set(NAVER_SYMBOLS), {"^KS11", "^KQ11"})

    def test_router_has_both_sources(self):
        router = PriceRouter(REPO_ROOT / "market-briefs/morning-0600/scoreboard/prices")
        self.assertTrue(hasattr(router, "naver") and hasattr(router, "yahoo"))


if __name__ == "__main__":
    unittest.main()
