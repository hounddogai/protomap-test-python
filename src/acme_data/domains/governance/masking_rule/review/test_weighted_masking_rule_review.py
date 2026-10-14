"""Tests of weighted masking rule review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.review.weighted_masking_rule_review import (
    WeightedMaskingRuleReviewStatus,
    default_weighted_masking_rule_review_engine,
    new_memory_weighted_masking_rule_review_store,
    new_weighted_masking_rule_review,
    to_weighted_masking_rule_review_view,
    to_weighted_masking_rule_review_views,
)


class WeightedMaskingRuleReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_masking_rule_review("code-11", "name-72")
        self.assertEqual(item.status, WeightedMaskingRuleReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_masking_rule_review("code-11", "name-72")
        try:
            item.move_to(WeightedMaskingRuleReviewStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMaskingRuleReviewStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_masking_rule_review("code-11", "name-72")
        item.status = WeightedMaskingRuleReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMaskingRuleReviewStatus.IDLE)


class MemoryWeightedMaskingRuleReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_masking_rule_review_store()
        item = new_weighted_masking_rule_review("code-11", "name-72")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedMaskingRuleReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_masking_rule_review_engine()
        item = new_weighted_masking_rule_review("code-11", "name-72")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedMaskingRuleReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_masking_rule_review("code-11", "name-72")
        view = to_weighted_masking_rule_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_masking_rule_review_views([item, item])), 2, "views")
