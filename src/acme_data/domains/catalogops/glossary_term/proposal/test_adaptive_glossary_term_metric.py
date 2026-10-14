"""Tests of adaptive glossary term metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.proposal.adaptive_glossary_term_metric import (
    AdaptiveGlossaryTermMetricStatus,
    default_adaptive_glossary_term_metric_engine,
    new_adaptive_glossary_term_metric,
    new_memory_adaptive_glossary_term_metric_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveGlossaryTermMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_glossary_term_metric("code-182", "name-817")
        self.assertEqual(item.status, AdaptiveGlossaryTermMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_glossary_term_metric("code-182", "name-817")
        try:
            item.move_to(AdaptiveGlossaryTermMetricStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGlossaryTermMetricStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_glossary_term_metric("code-182", "name-817")
        item.status = AdaptiveGlossaryTermMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGlossaryTermMetricStatus.CREATED)


class MemoryAdaptiveGlossaryTermMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_glossary_term_metric_store()
        item = new_adaptive_glossary_term_metric("code-182", "name-817")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveGlossaryTermMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_glossary_term_metric_engine(new_registry())
        item = new_adaptive_glossary_term_metric("code-182", "name-817")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
