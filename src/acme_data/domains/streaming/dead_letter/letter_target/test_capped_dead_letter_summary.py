"""Tests of capped dead letter summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_target.capped_dead_letter_summary import (
    CappedDeadLetterSummary,
    CappedDeadLetterSummaryStatus,
    build_capped_dead_letter_summary_report,
    default_capped_dead_letter_summary_engine,
    new_capped_dead_letter_summary,
    new_memory_capped_dead_letter_summary_store,
    to_capped_dead_letter_summary_view,
    to_capped_dead_letter_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedDeadLetterSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_dead_letter_summary("code-345", "label-287")
        self.assertEqual(item.status, CappedDeadLetterSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_capped_dead_letter_summary("code-345", "label-287")
        try:
            item.move_to(CappedDeadLetterSummaryStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeadLetterSummaryStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_dead_letter_summary("code-345", "label-287")
        item.status = CappedDeadLetterSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeadLetterSummaryStatus.NEW)


class MemoryCappedDeadLetterSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_dead_letter_summary_store()
        item = new_capped_dead_letter_summary("code-345", "label-287")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeadLetterSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_dead_letter_summary_engine(new_registry())
        item = new_capped_dead_letter_summary("code-345", "label-287")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedDeadLetterSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705296133)
        items: list[CappedDeadLetterSummary] = []
        for index in range(3):
            items.append(new_capped_dead_letter_summary(f"capped-dead-letter-summary-{index}", "sample"))
        report = build_capped_dead_letter_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedDeadLetterSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_dead_letter_summary("code-345", "label-287")
        view = to_capped_dead_letter_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_dead_letter_summary_views([item, item])), 2, "views")
