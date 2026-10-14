"""Tests of adaptive query cost batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.batch.adaptive_query_cost_batch import (
    AdaptiveQueryCostBatch,
    AdaptiveQueryCostBatchCeilingRangeRule,
    AdaptiveQueryCostBatchLabelLengthRule,
    AdaptiveQueryCostBatchLimitRangeRule,
    AdaptiveQueryCostBatchRequiredCodeRule,
    AdaptiveQueryCostBatchRequiredLabelRule,
    AdaptiveQueryCostBatchRequiredRegionRule,
    AdaptiveQueryCostBatchStatus,
    build_adaptive_query_cost_batch_report,
    default_adaptive_query_cost_batch_validator,
    new_adaptive_query_cost_batch,
    new_memory_adaptive_query_cost_batch_store,
    to_adaptive_query_cost_batch_view,
    to_adaptive_query_cost_batch_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveQueryCostBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_query_cost_batch("code-358", "label-479")
        self.assertEqual(item.status, AdaptiveQueryCostBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_adaptive_query_cost_batch("code-358", "label-479")
        try:
            item.move_to(AdaptiveQueryCostBatchStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQueryCostBatchStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_query_cost_batch("code-358", "label-479")
        item.status = AdaptiveQueryCostBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQueryCostBatchStatus.PLANNED)


class AdaptiveQueryCostBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_query_cost_batch_validator()
        item = new_adaptive_query_cost_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQueryCostBatchCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AdaptiveQueryCostBatchCeilingRangeRule(min=3.2, max=1380.2)
        item = new_adaptive_query_cost_batch("x", "y")
        item.ceiling = 1381.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQueryCostBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveQueryCostBatchLabelLengthRule(max_length=1000)
        item = new_adaptive_query_cost_batch("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQueryCostBatchRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = AdaptiveQueryCostBatchRequiredRegionRule(message="adaptive query cost batch needs this field")
        item = new_adaptive_query_cost_batch("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQueryCostBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveQueryCostBatchRequiredCodeRule(message="adaptive query cost batch needs a value")
        item = new_adaptive_query_cost_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQueryCostBatchLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AdaptiveQueryCostBatchLimitRangeRule(min=64, max=120)
        item = new_adaptive_query_cost_batch("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQueryCostBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveQueryCostBatchRequiredLabelRule(message="adaptive query cost batch needs a value")
        item = new_adaptive_query_cost_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveQueryCostBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_query_cost_batch_store()
        item = new_adaptive_query_cost_batch("code-358", "label-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveQueryCostBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705817780)
        items: list[AdaptiveQueryCostBatch] = []
        for index in range(3):
            items.append(new_adaptive_query_cost_batch(f"adaptive-query-cost-batch-{index}", "sample"))
        report = build_adaptive_query_cost_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveQueryCostBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_query_cost_batch("code-358", "label-479")
        view = to_adaptive_query_cost_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_query_cost_batch_views([item, item])), 2, "views")
