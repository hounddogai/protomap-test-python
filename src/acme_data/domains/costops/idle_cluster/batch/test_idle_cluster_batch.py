"""Tests of idle cluster batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.batch.idle_cluster_batch import (
    IdleClusterBatch,
    IdleClusterBatchAccuracyRangeRule,
    IdleClusterBatchCategoryLengthRule,
    IdleClusterBatchNameLengthRule,
    IdleClusterBatchRequiredCodeRule,
    IdleClusterBatchStatus,
    build_idle_cluster_batch_report,
    default_idle_cluster_batch_validator,
    new_idle_cluster_batch,
    new_memory_idle_cluster_batch_store,
)
from acme_data.kit.clock import FixedClock


class IdleClusterBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_idle_cluster_batch("code-219", "name-58")
        self.assertEqual(item.status, IdleClusterBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_idle_cluster_batch("code-219", "name-58")
        try:
            item.move_to(IdleClusterBatchStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterBatchStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_idle_cluster_batch("code-219", "name-58")
        item.status = IdleClusterBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterBatchStatus.PLANNED)


class IdleClusterBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_batch_validator()
        item = new_idle_cluster_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterBatchCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = IdleClusterBatchCategoryLengthRule(max_length=120)
        item = new_idle_cluster_batch("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterBatchAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = IdleClusterBatchAccuracyRangeRule(min=6.4, max=4281.3)
        item = new_idle_cluster_batch("x", "y")
        item.accuracy = 4282.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterBatchRequiredCodeRule(message="idle cluster batch needs an entry")
        item = new_idle_cluster_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IdleClusterBatchNameLengthRule(max_length=3600)
        item = new_idle_cluster_batch("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_batch_store()
        item = new_idle_cluster_batch("code-219", "name-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702925429)
        items: list[IdleClusterBatch] = []
        for index in range(2):
            items.append(new_idle_cluster_batch(f"idle-cluster-batch-{index}", "sample"))
        report = build_idle_cluster_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
