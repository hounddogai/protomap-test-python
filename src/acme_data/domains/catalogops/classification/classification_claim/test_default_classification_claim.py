"""Tests of default classification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_claim.default_classification_claim import (
    DefaultClassificationClaimStatus,
    default_default_classification_claim_engine,
    new_default_classification_claim,
    new_memory_default_classification_claim_store,
    to_default_classification_claim_view,
    to_default_classification_claim_views,
)
from acme_data.kit.flags import new_registry


class DefaultClassificationClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_classification_claim("code-226", "title-131")
        self.assertEqual(item.status, DefaultClassificationClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_default_classification_claim("code-226", "title-131")
        try:
            item.move_to(DefaultClassificationClaimStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationClaimStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_classification_claim("code-226", "title-131")
        item.status = DefaultClassificationClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationClaimStatus.IDLE)


class MemoryDefaultClassificationClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_classification_claim_store()
        item = new_default_classification_claim("code-226", "title-131")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultClassificationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_classification_claim_engine(new_registry())
        item = new_default_classification_claim("code-226", "title-131")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultClassificationClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_classification_claim("code-226", "title-131")
        view = to_default_classification_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_classification_claim_views([item, item])), 2, "views")
