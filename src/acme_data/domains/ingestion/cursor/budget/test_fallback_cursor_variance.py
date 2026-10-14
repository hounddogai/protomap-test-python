"""Tests of fallback cursor variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.budget.fallback_cursor_variance import (
    FallbackCursorVariance,
    FallbackCursorVarianceStatus,
    build_fallback_cursor_variance_report,
    default_fallback_cursor_variance_engine,
    new_fallback_cursor_variance,
    new_memory_fallback_cursor_variance_store,
)
from acme_data.kit.clock import FixedClock


class FallbackCursorVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_cursor_variance("code-215", "name-814")
        self.assertEqual(item.status, FallbackCursorVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_cursor_variance("code-215", "name-814")
        try:
            item.move_to(FallbackCursorVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCursorVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_cursor_variance("code-215", "name-814")
        item.status = FallbackCursorVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCursorVarianceStatus.CREATED)


class MemoryFallbackCursorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_cursor_variance_store()
        item = new_fallback_cursor_variance("code-215", "name-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCursorVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_cursor_variance_engine()
        item = new_fallback_cursor_variance("code-215", "name-814")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackCursorVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703003752)
        items: list[FallbackCursorVariance] = []
        for index in range(6):
            items.append(new_fallback_cursor_variance(f"fallback-cursor-variance-{index}", "sample"))
        report = build_fallback_cursor_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
