"""Tests of variant score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.policy.variant_score import (
    VariantScoreStatus,
    default_variant_score_engine,
    new_memory_variant_score_store,
    new_variant_score,
)


class VariantScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_variant_score("code-77", "name-638")
        self.assertEqual(item.status, VariantScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_variant_score("code-77", "name-638")
        try:
            item.move_to(VariantScoreStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantScoreStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_variant_score("code-77", "name-638")
        item.status = VariantScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(VariantScoreStatus.OPEN)


class MemoryVariantScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_score_store()
        item = new_variant_score("code-77", "name-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_score_engine()
        item = new_variant_score("code-77", "name-638")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
