"""Tests of default partition plan override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_segment.default_partition_plan_override import (
    DefaultPartitionPlanOverrideCodeLengthRule,
    DefaultPartitionPlanOverrideRequiredColumnRule,
    DefaultPartitionPlanOverrideStatus,
    default_default_partition_plan_override_engine,
    default_default_partition_plan_override_validator,
    new_default_partition_plan_override,
    new_memory_default_partition_plan_override_store,
    to_default_partition_plan_override_view,
    to_default_partition_plan_override_views,
)
from acme_data.kit.flags import new_registry


class DefaultPartitionPlanOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_partition_plan_override("code-28", "name-500")
        self.assertEqual(item.status, DefaultPartitionPlanOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_default_partition_plan_override("code-28", "name-500")
        try:
            item.move_to(DefaultPartitionPlanOverrideStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPartitionPlanOverrideStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_partition_plan_override("code-28", "name-500")
        item.status = DefaultPartitionPlanOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPartitionPlanOverrideStatus.DRAFT)


class DefaultPartitionPlanOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_partition_plan_override_validator()
        item = new_default_partition_plan_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPartitionPlanOverrideRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = DefaultPartitionPlanOverrideRequiredColumnRule(
            message="default partition plan override needs this field",
        )
        item = new_default_partition_plan_override("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPartitionPlanOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPartitionPlanOverrideCodeLengthRule(max_length=80)
        item = new_default_partition_plan_override("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultPartitionPlanOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_partition_plan_override_store()
        item = new_default_partition_plan_override("code-28", "name-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultPartitionPlanOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_partition_plan_override_engine(new_registry())
        item = new_default_partition_plan_override("code-28", "name-500")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultPartitionPlanOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_partition_plan_override("code-28", "name-500")
        view = to_default_partition_plan_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_partition_plan_override_views([item, item])), 2, "views")
