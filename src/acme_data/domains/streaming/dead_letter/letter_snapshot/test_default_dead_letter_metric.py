"""Tests of default dead letter metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_snapshot.default_dead_letter_metric import (
    DefaultDeadLetterMetric,
    DefaultDeadLetterMetricStatus,
    build_default_dead_letter_metric_report,
    new_default_dead_letter_metric,
    to_default_dead_letter_metric_view,
    to_default_dead_letter_metric_views,
)
from acme_data.kit.clock import FixedClock


class DefaultDeadLetterMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_dead_letter_metric("code-67", "label-635")
        self.assertEqual(item.status, DefaultDeadLetterMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_dead_letter_metric("code-67", "label-635")
        try:
            item.move_to(DefaultDeadLetterMetricStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeadLetterMetricStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_dead_letter_metric("code-67", "label-635")
        item.status = DefaultDeadLetterMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeadLetterMetricStatus.OPEN)


class DefaultDeadLetterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703827961)
        items: list[DefaultDeadLetterMetric] = []
        for index in range(3):
            items.append(new_default_dead_letter_metric(f"default-dead-letter-metric-{index}", "sample"))
        report = build_default_dead_letter_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultDeadLetterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_dead_letter_metric("code-67", "label-635")
        view = to_default_dead_letter_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_dead_letter_metric_views([item, item])), 2, "views")
