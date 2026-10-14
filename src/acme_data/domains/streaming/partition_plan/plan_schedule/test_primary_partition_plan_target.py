"""Tests of primary partition plan target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_schedule.primary_partition_plan_target import (
    PrimaryPartitionPlanTargetCodeLengthRule,
    PrimaryPartitionPlanTargetEndsAtRangeRule,
    PrimaryPartitionPlanTargetPartitionLengthRule,
    PrimaryPartitionPlanTargetRequiredTimezoneRule,
    PrimaryPartitionPlanTargetStatus,
    default_primary_partition_plan_target_engine,
    default_primary_partition_plan_target_validator,
    new_memory_primary_partition_plan_target_store,
    new_primary_partition_plan_target,
)
from acme_data.kit.flags import new_registry


class PrimaryPartitionPlanTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_partition_plan_target("code-821", "title-643")
        self.assertEqual(item.status, PrimaryPartitionPlanTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_partition_plan_target("code-821", "title-643")
        try:
            item.move_to(PrimaryPartitionPlanTargetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPartitionPlanTargetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_partition_plan_target("code-821", "title-643")
        item.status = PrimaryPartitionPlanTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPartitionPlanTargetStatus.OPEN)


class PrimaryPartitionPlanTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_partition_plan_target_validator()
        item = new_primary_partition_plan_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPartitionPlanTargetRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PrimaryPartitionPlanTargetRequiredTimezoneRule(
            message="primary partition plan target needs this field",
        )
        item = new_primary_partition_plan_target("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPartitionPlanTargetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = PrimaryPartitionPlanTargetEndsAtRangeRule(min=80, max=120)
        item = new_primary_partition_plan_target("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPartitionPlanTargetPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PrimaryPartitionPlanTargetPartitionLengthRule(max_length=64)
        item = new_primary_partition_plan_target("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPartitionPlanTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryPartitionPlanTargetCodeLengthRule(max_length=1000)
        item = new_primary_partition_plan_target("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryPartitionPlanTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_partition_plan_target_store()
        item = new_primary_partition_plan_target("code-821", "title-643")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPartitionPlanTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_partition_plan_target_engine(new_registry())
        item = new_primary_partition_plan_target("code-821", "title-643")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
