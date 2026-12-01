"""주장 추출 테스트. '브리핑이 하지 않은 말을 주장으로 만들지 않는 것'이 첫 번째 조건이다."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scoreboard.claim import canonical_claim_id  # noqa: E402
from scoreboard.extract import claims_from_conclusion, extract  # noqa: E402

SOURCE = {"kind": "BRIEF", "repo": "r", "path": "market-briefs/morning-0600/2026-11-24-0530.html", "commit_sha": "a" * 40, "channel": "morning-0600"}


class ExtractTest(unittest.TestCase):
    def test_claim_id_is_canonical_hash_of_what_was_said(self):
        claims = claims_from_conclusion(
            "한국장은 강한 반등 출발이 예상되지만, 첫 30분 수급 확인 전에는 추격보다 눌림 대응이 낫다.",
            source=SOURCE,
            decision_at="2026-11-24T05:30:00+09:00",
            as_of="2026-11-24T05:30:00+09:00",
        )
        self.assertEqual(len(claims), 3)  # 1·5·20세션
        for claim in claims:
            self.assertEqual(claim["claim_id"], canonical_claim_id(claim))
        self.assertEqual(len({claim["claim_id"] for claim in claims}), 3)

    def test_claim_id_changes_when_horizon_changes(self):
        base = claims_from_conclusion(
            "한국장은 우호적 출발 가능성이 높다.",
            source=SOURCE,
            decision_at="2026-12-02T05:31:00+09:00",
            as_of="2026-12-02T05:31:00+09:00",
        )
        horizons = {claim["horizon"]["value"]: claim["claim_id"] for claim in base}
        self.assertEqual(set(horizons), {1, 5, 20})
        self.assertEqual(len(set(horizons.values())), 3)

    def test_conditional_stance_is_not_turned_into_a_claim(self):
        """'확인한 뒤 움직인다' 같은 조건·지침 문장은 방향 예측이 아니다."""
        claims = claims_from_conclusion(
            "한국은 현물 매수만 보지 말고 외국인 선물 매도 축소까지 확인한 뒤 움직인다. "
            "반등은 인정하되 추세 전환으로 선반영하지 않는다.",
            source=SOURCE,
            decision_at="2026-11-29T05:30:00+09:00",
            as_of="2026-11-29T05:30:00+09:00",
        )
        self.assertEqual(claims, [])

    def test_sentence_without_instrument_is_skipped(self):
        claims = claims_from_conclusion(
            "시장은 우호적 출발 가능성이 높다.",
            source=SOURCE,
            decision_at="2026-12-02T05:31:00+09:00",
            as_of="2026-12-02T05:31:00+09:00",
        )
        self.assertEqual(claims, [])

    def test_real_briefs_that_have_price_rows(self):
        brief = REPO_ROOT / "market-briefs/morning-0600/2026-11-23-0530.html"
        if not brief.exists():
            self.skipTest("브리핑 파일 없음")
        payload = extract(brief, repo_root=REPO_ROOT)
        checks = [claim for claim in payload["claims"] if claim["claim_kind"] == "CHECK"]
        self.assertEqual(len(checks), 4)
        self.assertEqual(payload["decision_at"], "2026-11-23T05:30:00+09:00")

    def test_real_brief_without_price_row_yields_directional_only(self):
        brief = REPO_ROOT / "market-briefs/morning-0600/2026-12-02-0530.html"
        if not brief.exists():
            self.skipTest("브리핑 파일 없음")
        payload = extract(brief, repo_root=REPO_ROOT)
        kinds = {claim["claim_kind"] for claim in payload["claims"]}
        self.assertEqual(kinds, {"DIRECTIONAL"})
        self.assertEqual(len(payload["claims"]), 3)


if __name__ == "__main__":
    unittest.main()
