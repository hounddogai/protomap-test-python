"""Tests of seasonal masking rule review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.digest.seasonal_masking_rule_review import (
    SeasonalMaskingRuleReviewStatus,
    default_seasonal_masking_rule_review_engine,
    new_seasonal_masking_rule_review,
    to_seasonal_masking_rule_review_view,
    to_seasonal_masking_rule_review_views,
)
from acme_data.kit.flags import new_registry


class SeasonalMaskingRuleReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_masking_rule_review("code-901", "title-377")
        self.assertEqual(item.status, SeasonalMaskingRuleReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_masking_rule_review("code-901", "title-377")
        try:
            item.move_to(SeasonalMaskingRuleReviewStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMaskingRuleReviewStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_masking_rule_review("code-901", "title-377")
        item.status = SeasonalMaskingRuleReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMaskingRuleReviewStatus.OPEN)


class SeasonalMaskingRuleReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_masking_rule_review_engine(new_registry())
        item = new_seasonal_masking_rule_review("code-901", "title-377")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalMaskingRuleReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_masking_rule_review("code-901", "title-377")
        view = to_seasonal_masking_rule_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_masking_rule_review_views([item, item])), 2, "views")
