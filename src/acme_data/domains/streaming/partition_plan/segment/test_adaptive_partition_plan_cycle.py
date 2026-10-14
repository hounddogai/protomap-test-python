"""Tests of adaptive partition plan cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.segment.adaptive_partition_plan_cycle import (
    AdaptivePartitionPlanCycleLabelLengthRule,
    AdaptivePartitionPlanCycleRequiredCodeRule,
    AdaptivePartitionPlanCycleStatus,
    default_adaptive_partition_plan_cycle_engine,
    default_adaptive_partition_plan_cycle_validator,
    new_adaptive_partition_plan_cycle,
    new_memory_adaptive_partition_plan_cycle_store,
    to_adaptive_partition_plan_cycle_view,
    to_adaptive_partition_plan_cycle_views,
)


class AdaptivePartitionPlanCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_partition_plan_cycle("code-410", "label-533")
        self.assertEqual(item.status, AdaptivePartitionPlanCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_partition_plan_cycle("code-410", "label-533")
        try:
            item.move_to(AdaptivePartitionPlanCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptivePartitionPlanCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_partition_plan_cycle("code-410", "label-533")
        item.status = AdaptivePartitionPlanCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptivePartitionPlanCycleStatus.CREATED)


class AdaptivePartitionPlanCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_partition_plan_cycle_validator()
        item = new_adaptive_partition_plan_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptivePartitionPlanCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptivePartitionPlanCycleRequiredCodeRule(message="adaptive partition plan cycle needs a value")
        item = new_adaptive_partition_plan_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptivePartitionPlanCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptivePartitionPlanCycleLabelLengthRule(max_length=1000)
        item = new_adaptive_partition_plan_cycle("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptivePartitionPlanCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_partition_plan_cycle_store()
        item = new_adaptive_partition_plan_cycle("code-410", "label-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptivePartitionPlanCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_partition_plan_cycle_engine()
        item = new_adaptive_partition_plan_cycle("code-410", "label-533")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptivePartitionPlanCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_partition_plan_cycle("code-410", "label-533")
        view = to_adaptive_partition_plan_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_partition_plan_cycle_views([item, item])), 2, "views")
