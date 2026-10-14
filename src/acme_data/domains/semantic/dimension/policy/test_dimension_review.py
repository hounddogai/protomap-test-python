"""Tests of dimension review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.policy.dimension_review import (
    DimensionReviewStatus,
    default_dimension_review_engine,
    new_dimension_review,
)


class DimensionReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_dimension_review("code-501", "name-388")
        self.assertEqual(item.status, DimensionReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_dimension_review("code-501", "name-388")
        try:
            item.move_to(DimensionReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_dimension_review("code-501", "name-388")
        item.status = DimensionReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DimensionReviewStatus.CREATED)


class DimensionReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_review_engine()
        item = new_dimension_review("code-501", "name-388")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
