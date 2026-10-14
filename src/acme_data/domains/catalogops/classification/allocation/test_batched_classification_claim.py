"""Tests of batched classification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.allocation.batched_classification_claim import (
    BatchedClassificationClaimStatus,
    default_batched_classification_claim_engine,
    new_batched_classification_claim,
    to_batched_classification_claim_view,
    to_batched_classification_claim_views,
)
from acme_data.kit.flags import new_registry


class BatchedClassificationClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_classification_claim("code-755", "title-467")
        self.assertEqual(item.status, BatchedClassificationClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_classification_claim("code-755", "title-467")
        try:
            item.move_to(BatchedClassificationClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedClassificationClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_classification_claim("code-755", "title-467")
        item.status = BatchedClassificationClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedClassificationClaimStatus.CREATED)


class BatchedClassificationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_classification_claim_engine(new_registry())
        item = new_batched_classification_claim("code-755", "title-467")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedClassificationClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_classification_claim("code-755", "title-467")
        view = to_batched_classification_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_classification_claim_views([item, item])), 2, "views")
