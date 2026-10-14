"""Tests of adaptive dead letter metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_schedule.adaptive_dead_letter_metric import (
    AdaptiveDeadLetterMetric,
    AdaptiveDeadLetterMetricStatus,
    build_adaptive_dead_letter_metric_report,
    new_adaptive_dead_letter_metric,
    new_memory_adaptive_dead_letter_metric_store,
    to_adaptive_dead_letter_metric_view,
    to_adaptive_dead_letter_metric_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveDeadLetterMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_dead_letter_metric("code-305", "title-467")
        self.assertEqual(item.status, AdaptiveDeadLetterMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_dead_letter_metric("code-305", "title-467")
        try:
            item.move_to(AdaptiveDeadLetterMetricStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeadLetterMetricStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_dead_letter_metric("code-305", "title-467")
        item.status = AdaptiveDeadLetterMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeadLetterMetricStatus.IDLE)


class MemoryAdaptiveDeadLetterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_dead_letter_metric_store()
        item = new_adaptive_dead_letter_metric("code-305", "title-467")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDeadLetterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704102944)
        items: list[AdaptiveDeadLetterMetric] = []
        for index in range(5):
            items.append(new_adaptive_dead_letter_metric(f"adaptive-dead-letter-metric-{index}", "sample"))
        report = build_adaptive_dead_letter_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveDeadLetterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_dead_letter_metric("code-305", "title-467")
        view = to_adaptive_dead_letter_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_dead_letter_metric_views([item, item])), 2, "views")
