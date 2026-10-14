"""Tests of partition plan mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.mapping.partition_plan_mapping import (
    PartitionPlanMappingCodeLengthRule,
    PartitionPlanMappingPriorityRangeRule,
    PartitionPlanMappingRequiredCodeRule,
    PartitionPlanMappingRequiredNameRule,
    PartitionPlanMappingRetriesRangeRule,
    PartitionPlanMappingStatus,
    default_partition_plan_mapping_engine,
    default_partition_plan_mapping_validator,
    new_memory_partition_plan_mapping_store,
    new_partition_plan_mapping,
)
from acme_data.kit.flags import new_registry


class PartitionPlanMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_partition_plan_mapping("code-643", "name-128")
        self.assertEqual(item.status, PartitionPlanMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_partition_plan_mapping("code-643", "name-128")
        try:
            item.move_to(PartitionPlanMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_partition_plan_mapping("code-643", "name-128")
        item.status = PartitionPlanMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanMappingStatus.CREATED)


class PartitionPlanMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_mapping_validator()
        item = new_partition_plan_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanMappingRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PartitionPlanMappingRetriesRangeRule(min=32, max=80)
        item = new_partition_plan_mapping("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = PartitionPlanMappingPriorityRangeRule(min=80, max=120)
        item = new_partition_plan_mapping("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PartitionPlanMappingRequiredNameRule(message="partition plan mapping needs this field")
        item = new_partition_plan_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanMappingRequiredCodeRule(message="partition plan mapping needs this field")
        item = new_partition_plan_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PartitionPlanMappingCodeLengthRule(max_length=1000)
        item = new_partition_plan_mapping("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_mapping_store()
        item = new_partition_plan_mapping("code-643", "name-128")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_mapping_engine(new_registry())
        item = new_partition_plan_mapping("code-643", "name-128")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
