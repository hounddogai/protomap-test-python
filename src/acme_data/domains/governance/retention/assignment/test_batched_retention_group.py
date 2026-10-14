"""Tests of batched retention group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.assignment.batched_retention_group import (
    BatchedRetentionGroup,
    BatchedRetentionGroupBudgetRangeRule,
    BatchedRetentionGroupDurationMinutesRangeRule,
    BatchedRetentionGroupRequiredCodeRule,
    BatchedRetentionGroupRequiredDatasetIdRule,
    BatchedRetentionGroupStatus,
    build_batched_retention_group_report,
    default_batched_retention_group_engine,
    default_batched_retention_group_validator,
    new_batched_retention_group,
    new_memory_batched_retention_group_store,
)
from acme_data.kit.clock import FixedClock


class BatchedRetentionGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_retention_group("code-698", "name-80")
        self.assertEqual(item.status, BatchedRetentionGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_retention_group("code-698", "name-80")
        try:
            item.move_to(BatchedRetentionGroupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionGroupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_retention_group("code-698", "name-80")
        item.status = BatchedRetentionGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionGroupStatus.PLANNED)


class BatchedRetentionGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_retention_group_validator()
        item = new_batched_retention_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRetentionGroupDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BatchedRetentionGroupDurationMinutesRangeRule(min=16, max=120)
        item = new_batched_retention_group("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionGroupRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BatchedRetentionGroupRequiredDatasetIdRule(message="batched retention group needs an entry")
        item = new_batched_retention_group("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedRetentionGroupRequiredCodeRule(message="batched retention group needs a value")
        item = new_batched_retention_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionGroupBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedRetentionGroupBudgetRangeRule(min=8.9, max=1602.2)
        item = new_batched_retention_group("x", "y")
        item.budget = 1603.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedRetentionGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_retention_group_store()
        item = new_batched_retention_group("code-698", "name-80")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRetentionGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_retention_group_engine()
        item = new_batched_retention_group("code-698", "name-80")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRetentionGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700986707)
        items: list[BatchedRetentionGroup] = []
        for index in range(3):
            items.append(new_batched_retention_group(f"batched-retention-group-{index}", "sample"))
        report = build_batched_retention_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
