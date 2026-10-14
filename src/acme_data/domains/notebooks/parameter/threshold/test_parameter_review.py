"""Tests of parameter review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.threshold.parameter_review import (
    ParameterReviewStatus,
    default_parameter_review_engine,
    new_memory_parameter_review_store,
    new_parameter_review,
)
from acme_data.kit.flags import new_registry


class ParameterReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_review("code-421", "title-458")
        self.assertEqual(item.status, ParameterReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_parameter_review("code-421", "title-458")
        try:
            item.move_to(ParameterReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_review("code-421", "title-458")
        item.status = ParameterReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterReviewStatus.REQUESTED)


class MemoryParameterReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_review_store()
        item = new_parameter_review("code-421", "title-458")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_review_engine(new_registry())
        item = new_parameter_review("code-421", "title-458")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
