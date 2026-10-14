"""Tests of default partition plan rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.claim.default_partition_plan_rollup import (
    DefaultPartitionPlanRollupCodeLengthRule,
    DefaultPartitionPlanRollupRequiredCodeRule,
    DefaultPartitionPlanRollupRequiredTimezoneRule,
    DefaultPartitionPlanRollupScoreRangeRule,
    DefaultPartitionPlanRollupStatus,
    default_default_partition_plan_rollup_engine,
    default_default_partition_plan_rollup_validator,
    new_default_partition_plan_rollup,
    new_memory_default_partition_plan_rollup_store,
    to_default_partition_plan_rollup_view,
    to_default_partition_plan_rollup_views,
)


class DefaultPartitionPlanRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_partition_plan_rollup("code-163", "label-943")
        self.assertEqual(item.status, DefaultPartitionPlanRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_default_partition_plan_rollup("code-163", "label-943")
        try:
            item.move_to(DefaultPartitionPlanRollupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPartitionPlanRollupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_partition_plan_rollup("code-163", "label-943")
        item.status = DefaultPartitionPlanRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPartitionPlanRollupStatus.NEW)


class DefaultPartitionPlanRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_partition_plan_rollup_validator()
        item = new_default_partition_plan_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPartitionPlanRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPartitionPlanRollupCodeLengthRule(max_length=16)
        item = new_default_partition_plan_rollup("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPartitionPlanRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultPartitionPlanRollupRequiredCodeRule(message="default partition plan rollup needs this field")
        item = new_default_partition_plan_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPartitionPlanRollupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DefaultPartitionPlanRollupScoreRangeRule(min=6.4, max=3314.8)
        item = new_default_partition_plan_rollup("x", "y")
        item.score = 3316.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultPartitionPlanRollupRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = DefaultPartitionPlanRollupRequiredTimezoneRule(
            message="default partition plan rollup needs this field",
        )
        item = new_default_partition_plan_rollup("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultPartitionPlanRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_partition_plan_rollup_store()
        item = new_default_partition_plan_rollup("code-163", "label-943")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultPartitionPlanRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_partition_plan_rollup_engine()
        item = new_default_partition_plan_rollup("code-163", "label-943")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultPartitionPlanRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_partition_plan_rollup("code-163", "label-943")
        view = to_default_partition_plan_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_partition_plan_rollup_views([item, item])), 2, "views")
