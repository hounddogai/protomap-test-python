"""Tests of weighted domain summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_segment.weighted_domain_summary import (
    WeightedDomainSummaryStatus,
    default_weighted_domain_summary_engine,
    new_memory_weighted_domain_summary_store,
    new_weighted_domain_summary,
)


class WeightedDomainSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_domain_summary("code-150", "title-593")
        self.assertEqual(item.status, WeightedDomainSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_domain_summary("code-150", "title-593")
        try:
            item.move_to(WeightedDomainSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDomainSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_domain_summary("code-150", "title-593")
        item.status = WeightedDomainSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDomainSummaryStatus.OPEN)


class MemoryWeightedDomainSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_domain_summary_store()
        item = new_weighted_domain_summary("code-150", "title-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDomainSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_domain_summary_engine()
        item = new_weighted_domain_summary("code-150", "title-593")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
