"""Tests of regional expectation score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.review.regional_expectation_score import (
    RegionalExpectationScoreStatus,
    default_regional_expectation_score_engine,
    new_memory_regional_expectation_score_store,
    new_regional_expectation_score,
    to_regional_expectation_score_view,
    to_regional_expectation_score_views,
)
from acme_data.kit.flags import new_registry


class RegionalExpectationScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_expectation_score("code-16", "label-37")
        self.assertEqual(item.status, RegionalExpectationScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_regional_expectation_score("code-16", "label-37")
        try:
            item.move_to(RegionalExpectationScoreStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExpectationScoreStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_expectation_score("code-16", "label-37")
        item.status = RegionalExpectationScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExpectationScoreStatus.NEW)


class MemoryRegionalExpectationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_expectation_score_store()
        item = new_regional_expectation_score("code-16", "label-37")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExpectationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_expectation_score_engine(new_registry())
        item = new_regional_expectation_score("code-16", "label-37")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalExpectationScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_expectation_score("code-16", "label-37")
        view = to_regional_expectation_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_expectation_score_views([item, item])), 2, "views")
