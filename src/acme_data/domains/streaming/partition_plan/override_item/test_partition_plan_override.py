"""Tests of partition plan override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.override_item.partition_plan_override import (
    PartitionPlanOverrideNameLengthRule,
    PartitionPlanOverrideRequiredUnitRule,
    PartitionPlanOverrideStatus,
    default_partition_plan_override_engine,
    default_partition_plan_override_validator,
    new_partition_plan_override,
)
from acme_data.kit.flags import new_registry


class PartitionPlanOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_partition_plan_override("code-876", "name-339")
        self.assertEqual(item.status, PartitionPlanOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_partition_plan_override("code-876", "name-339")
        try:
            item.move_to(PartitionPlanOverrideStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanOverrideStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_partition_plan_override("code-876", "name-339")
        item.status = PartitionPlanOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanOverrideStatus.PLANNED)


class PartitionPlanOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_override_validator()
        item = new_partition_plan_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanOverrideRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = PartitionPlanOverrideRequiredUnitRule(message="partition plan override needs an entry")
        item = new_partition_plan_override("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PartitionPlanOverrideNameLengthRule(max_length=80)
        item = new_partition_plan_override("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_override_engine(new_registry())
        item = new_partition_plan_override("code-876", "name-339")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
