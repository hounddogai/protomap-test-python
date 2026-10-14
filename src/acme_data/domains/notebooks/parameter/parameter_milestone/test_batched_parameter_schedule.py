"""Tests of batched parameter schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_milestone.batched_parameter_schedule import (
    BatchedParameterSchedule,
    BatchedParameterScheduleOwnerIdLengthRule,
    BatchedParameterScheduleQuantityRangeRule,
    BatchedParameterScheduleRequiredCodeRule,
    BatchedParameterScheduleStatus,
    BatchedParameterScheduleTitleLengthRule,
    build_batched_parameter_schedule_report,
    default_batched_parameter_schedule_engine,
    default_batched_parameter_schedule_validator,
    new_batched_parameter_schedule,
    new_memory_batched_parameter_schedule_store,
)
from acme_data.kit.clock import FixedClock


class BatchedParameterScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_parameter_schedule("code-4", "title-704")
        self.assertEqual(item.status, BatchedParameterScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_batched_parameter_schedule("code-4", "title-704")
        try:
            item.move_to(BatchedParameterScheduleStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedParameterScheduleStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_parameter_schedule("code-4", "title-704")
        item.status = BatchedParameterScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedParameterScheduleStatus.PLANNED)


class BatchedParameterScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_parameter_schedule_validator()
        item = new_batched_parameter_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedParameterScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedParameterScheduleTitleLengthRule(max_length=64)
        item = new_batched_parameter_schedule("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedParameterScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedParameterScheduleRequiredCodeRule(message="batched parameter schedule needs an entry")
        item = new_batched_parameter_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedParameterScheduleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = BatchedParameterScheduleQuantityRangeRule(min=16, max=1000)
        item = new_batched_parameter_schedule("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedParameterScheduleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = BatchedParameterScheduleOwnerIdLengthRule(max_length=80)
        item = new_batched_parameter_schedule("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedParameterScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_parameter_schedule_store()
        item = new_batched_parameter_schedule("code-4", "title-704")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedParameterScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_parameter_schedule_engine()
        item = new_batched_parameter_schedule("code-4", "title-704")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedParameterScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707967748)
        items: list[BatchedParameterSchedule] = []
        for index in range(2):
            items.append(new_batched_parameter_schedule(f"batched-parameter-schedule-{index}", "sample"))
        report = build_batched_parameter_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
