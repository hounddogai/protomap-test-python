"""Tests of expectation variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.variance.expectation_variance import (
    ExpectationVarianceStatus,
    default_expectation_variance_engine,
    new_expectation_variance,
    new_memory_expectation_variance_store,
    to_expectation_variance_view,
    to_expectation_variance_views,
)
from acme_data.kit.flags import new_registry


class ExpectationVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_expectation_variance("code-254", "title-88")
        self.assertEqual(item.status, ExpectationVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_expectation_variance("code-254", "title-88")
        try:
            item.move_to(ExpectationVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_expectation_variance("code-254", "title-88")
        item.status = ExpectationVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationVarianceStatus.CREATED)


class MemoryExpectationVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_variance_store()
        item = new_expectation_variance("code-254", "title-88")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_variance_engine(new_registry())
        item = new_expectation_variance("code-254", "title-88")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_variance("code-254", "title-88")
        view = to_expectation_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_variance_views([item, item])), 2, "views")
