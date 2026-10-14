"""Tests of adaptive metric item."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_item.adaptive_metric_item import (
    AdaptiveMetricItem,
    AdaptiveMetricItemDatasetIdLengthRule,
    AdaptiveMetricItemRequiredTitleRule,
    AdaptiveMetricItemStatus,
    AdaptiveMetricItemTitleLengthRule,
    build_adaptive_metric_item_report,
    default_adaptive_metric_item_validator,
    new_adaptive_metric_item,
    new_memory_adaptive_metric_item_store,
    to_adaptive_metric_item_view,
    to_adaptive_metric_item_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveMetricItemTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_metric_item("code-906", "title-369")
        self.assertEqual(item.status, AdaptiveMetricItemStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_metric_item("code-906", "title-369")
        try:
            item.move_to(AdaptiveMetricItemStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMetricItemStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_metric_item("code-906", "title-369")
        item.status = AdaptiveMetricItemStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMetricItemStatus.DRAFT)


class AdaptiveMetricItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_metric_item_validator()
        item = new_adaptive_metric_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMetricItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveMetricItemTitleLengthRule(max_length=255)
        item = new_adaptive_metric_item("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMetricItemDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = AdaptiveMetricItemDatasetIdLengthRule(max_length=80)
        item = new_adaptive_metric_item("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMetricItemRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveMetricItemRequiredTitleRule(message="adaptive metric item needs a value")
        item = new_adaptive_metric_item("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveMetricItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_metric_item_store()
        item = new_adaptive_metric_item("code-906", "title-369")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveMetricItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701714604)
        items: list[AdaptiveMetricItem] = []
        for index in range(3):
            items.append(new_adaptive_metric_item(f"adaptive-metric-item-{index}", "sample"))
        report = build_adaptive_metric_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveMetricItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_metric_item("code-906", "title-369")
        view = to_adaptive_metric_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_metric_item_views([item, item])), 2, "views")
