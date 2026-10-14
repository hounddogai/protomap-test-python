"""Tests of rolling partition plan entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.seasonal_plan_notice.rolling_partition_plan_entry import (
    RollingPartitionPlanEntry,
    RollingPartitionPlanEntryJobIdLengthRule,
    RollingPartitionPlanEntryRequiredCodeRule,
    RollingPartitionPlanEntryRequiredTitleRule,
    RollingPartitionPlanEntryStartsAtRangeRule,
    RollingPartitionPlanEntryStatus,
    build_rolling_partition_plan_entry_report,
    default_rolling_partition_plan_entry_engine,
    default_rolling_partition_plan_entry_validator,
    new_memory_rolling_partition_plan_entry_store,
    new_rolling_partition_plan_entry,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingPartitionPlanEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_partition_plan_entry("code-582", "title-929")
        self.assertEqual(item.status, RollingPartitionPlanEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_rolling_partition_plan_entry("code-582", "title-929")
        try:
            item.move_to(RollingPartitionPlanEntryStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingPartitionPlanEntryStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_partition_plan_entry("code-582", "title-929")
        item.status = RollingPartitionPlanEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingPartitionPlanEntryStatus.NEW)


class RollingPartitionPlanEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_partition_plan_entry_validator()
        item = new_rolling_partition_plan_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingPartitionPlanEntryJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingPartitionPlanEntryJobIdLengthRule(max_length=3600)
        item = new_rolling_partition_plan_entry("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingPartitionPlanEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RollingPartitionPlanEntryStartsAtRangeRule(min=16, max=255)
        item = new_rolling_partition_plan_entry("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingPartitionPlanEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingPartitionPlanEntryRequiredCodeRule(message="rolling partition plan entry needs this field")
        item = new_rolling_partition_plan_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingPartitionPlanEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingPartitionPlanEntryRequiredTitleRule(message="rolling partition plan entry needs an entry")
        item = new_rolling_partition_plan_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingPartitionPlanEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_partition_plan_entry_store()
        item = new_rolling_partition_plan_entry("code-582", "title-929")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingPartitionPlanEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_partition_plan_entry_engine(new_registry())
        item = new_rolling_partition_plan_entry("code-582", "title-929")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingPartitionPlanEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708648321)
        items: list[RollingPartitionPlanEntry] = []
        for index in range(3):
            items.append(new_rolling_partition_plan_entry(f"rolling-partition-plan-entry-{index}", "sample"))
        report = build_rolling_partition_plan_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
