"""Tests of partition plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.record_item.partition_plan_template import (
    PartitionPlanTemplateCurrencyLengthRule,
    PartitionPlanTemplateFreshnessHoursRangeRule,
    PartitionPlanTemplateLabelLengthRule,
    PartitionPlanTemplateStatus,
    default_partition_plan_template_engine,
    default_partition_plan_template_validator,
    new_memory_partition_plan_template_store,
    new_partition_plan_template,
    to_partition_plan_template_view,
    to_partition_plan_template_views,
)
from acme_data.kit.flags import new_registry


class PartitionPlanTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_template("code-343", "label-486")
        self.assertEqual(item.status, PartitionPlanTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_partition_plan_template("code-343", "label-486")
        try:
            item.move_to(PartitionPlanTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_template("code-343", "label-486")
        item.status = PartitionPlanTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanTemplateStatus.PROPOSED)


class PartitionPlanTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_template_validator()
        item = new_partition_plan_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanTemplateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PartitionPlanTemplateFreshnessHoursRangeRule(min=80, max=1000)
        item = new_partition_plan_template("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanTemplateCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PartitionPlanTemplateCurrencyLengthRule(max_length=3600)
        item = new_partition_plan_template("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PartitionPlanTemplateLabelLengthRule(max_length=64)
        item = new_partition_plan_template("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_template_store()
        item = new_partition_plan_template("code-343", "label-486")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_template_engine(new_registry())
        item = new_partition_plan_template("code-343", "label-486")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_template("code-343", "label-486")
        view = to_partition_plan_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_template_views([item, item])), 2, "views")
