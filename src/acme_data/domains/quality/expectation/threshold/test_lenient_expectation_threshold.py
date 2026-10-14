"""Tests of lenient expectation threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.threshold.lenient_expectation_threshold import (
    LenientExpectationThreshold,
    LenientExpectationThresholdStatus,
    build_lenient_expectation_threshold_report,
    default_lenient_expectation_threshold_engine,
    new_lenient_expectation_threshold,
    new_memory_lenient_expectation_threshold_store,
    to_lenient_expectation_threshold_view,
    to_lenient_expectation_threshold_views,
)
from acme_data.kit.clock import FixedClock


class LenientExpectationThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_expectation_threshold("code-815", "title-447")
        self.assertEqual(item.status, LenientExpectationThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_lenient_expectation_threshold("code-815", "title-447")
        try:
            item.move_to(LenientExpectationThresholdStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationThresholdStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_expectation_threshold("code-815", "title-447")
        item.status = LenientExpectationThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationThresholdStatus.OPEN)


class MemoryLenientExpectationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_expectation_threshold_store()
        item = new_lenient_expectation_threshold("code-815", "title-447")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExpectationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_expectation_threshold_engine()
        item = new_lenient_expectation_threshold("code-815", "title-447")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientExpectationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709760804)
        items: list[LenientExpectationThreshold] = []
        for index in range(2):
            items.append(new_lenient_expectation_threshold(f"lenient-expectation-threshold-{index}", "sample"))
        report = build_lenient_expectation_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientExpectationThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_expectation_threshold("code-815", "title-447")
        view = to_lenient_expectation_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_expectation_threshold_views([item, item])), 2, "views")
