"""Tests of fallback parameter summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.milestone.fallback_parameter_summary import (
    FallbackParameterSummaryStatus,
    default_fallback_parameter_summary_engine,
    new_fallback_parameter_summary,
    new_memory_fallback_parameter_summary_store,
)


class FallbackParameterSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_parameter_summary("code-97", "title-325")
        self.assertEqual(item.status, FallbackParameterSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_fallback_parameter_summary("code-97", "title-325")
        try:
            item.move_to(FallbackParameterSummaryStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackParameterSummaryStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_parameter_summary("code-97", "title-325")
        item.status = FallbackParameterSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackParameterSummaryStatus.DRAFT)


class MemoryFallbackParameterSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_parameter_summary_store()
        item = new_fallback_parameter_summary("code-97", "title-325")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackParameterSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_parameter_summary_engine()
        item = new_fallback_parameter_summary("code-97", "title-325")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
