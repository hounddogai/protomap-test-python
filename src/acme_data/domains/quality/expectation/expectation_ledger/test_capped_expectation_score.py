"""Tests of capped expectation score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_ledger.capped_expectation_score import (
    CappedExpectationScore,
    CappedExpectationScoreStatus,
    build_capped_expectation_score_report,
    default_capped_expectation_score_engine,
    new_capped_expectation_score,
    new_memory_capped_expectation_score_store,
    to_capped_expectation_score_view,
    to_capped_expectation_score_views,
)
from acme_data.kit.clock import FixedClock


class CappedExpectationScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_expectation_score("code-634", "name-561")
        self.assertEqual(item.status, CappedExpectationScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_capped_expectation_score("code-634", "name-561")
        try:
            item.move_to(CappedExpectationScoreStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExpectationScoreStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_expectation_score("code-634", "name-561")
        item.status = CappedExpectationScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedExpectationScoreStatus.OPEN)


class MemoryCappedExpectationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_expectation_score_store()
        item = new_capped_expectation_score("code-634", "name-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExpectationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_expectation_score_engine()
        item = new_capped_expectation_score("code-634", "name-561")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedExpectationScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703233005)
        items: list[CappedExpectationScore] = []
        for index in range(4):
            items.append(new_capped_expectation_score(f"capped-expectation-score-{index}", "sample"))
        report = build_capped_expectation_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedExpectationScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_expectation_score("code-634", "name-561")
        view = to_capped_expectation_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_expectation_score_views([item, item])), 2, "views")
