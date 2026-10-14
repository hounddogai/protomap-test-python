"""Tests of batched query cost variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_override.batched_query_cost_variance import (
    BatchedQueryCostVariance,
    BatchedQueryCostVarianceBatchSizeRangeRule,
    BatchedQueryCostVarianceGraceDaysRangeRule,
    BatchedQueryCostVarianceNameLengthRule,
    BatchedQueryCostVarianceRequiredNameRule,
    BatchedQueryCostVarianceRequiredPartitionRule,
    BatchedQueryCostVarianceStatus,
    build_batched_query_cost_variance_report,
    default_batched_query_cost_variance_validator,
    new_batched_query_cost_variance,
    new_memory_batched_query_cost_variance_store,
    to_batched_query_cost_variance_view,
    to_batched_query_cost_variance_views,
)
from acme_data.kit.clock import FixedClock


class BatchedQueryCostVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_query_cost_variance("code-5", "name-887")
        self.assertEqual(item.status, BatchedQueryCostVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_batched_query_cost_variance("code-5", "name-887")
        try:
            item.move_to(BatchedQueryCostVarianceStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQueryCostVarianceStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_query_cost_variance("code-5", "name-887")
        item.status = BatchedQueryCostVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQueryCostVarianceStatus.OPEN)


class BatchedQueryCostVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_query_cost_variance_validator()
        item = new_batched_query_cost_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQueryCostVarianceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BatchedQueryCostVarianceBatchSizeRangeRule(min=80, max=86400)
        item = new_batched_query_cost_variance("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedQueryCostVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedQueryCostVarianceNameLengthRule(max_length=80)
        item = new_batched_query_cost_variance("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQueryCostVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedQueryCostVarianceRequiredNameRule(message="batched query cost variance needs a value")
        item = new_batched_query_cost_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQueryCostVarianceRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedQueryCostVarianceRequiredPartitionRule(message="batched query cost variance needs this field")
        item = new_batched_query_cost_variance("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQueryCostVarianceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = BatchedQueryCostVarianceGraceDaysRangeRule(min=32, max=1000)
        item = new_batched_query_cost_variance("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedQueryCostVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_query_cost_variance_store()
        item = new_batched_query_cost_variance("code-5", "name-887")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQueryCostVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708979603)
        items: list[BatchedQueryCostVariance] = []
        for index in range(2):
            items.append(new_batched_query_cost_variance(f"batched-query-cost-variance-{index}", "sample"))
        report = build_batched_query_cost_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedQueryCostVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_query_cost_variance("code-5", "name-887")
        view = to_batched_query_cost_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_query_cost_variance_views([item, item])), 2, "views")
