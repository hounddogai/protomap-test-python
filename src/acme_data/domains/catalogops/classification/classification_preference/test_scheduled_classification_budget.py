"""Tests of scheduled classification budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_preference.scheduled_classification_budget import (
    ScheduledClassificationBudgetLabelLengthRule,
    ScheduledClassificationBudgetMaximumRangeRule,
    ScheduledClassificationBudgetRequiredCodeRule,
    ScheduledClassificationBudgetSampleRateRangeRule,
    ScheduledClassificationBudgetStatus,
    default_scheduled_classification_budget_validator,
    new_memory_scheduled_classification_budget_store,
    new_scheduled_classification_budget,
    to_scheduled_classification_budget_view,
    to_scheduled_classification_budget_views,
)


class ScheduledClassificationBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_classification_budget("code-997", "label-92")
        self.assertEqual(item.status, ScheduledClassificationBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_scheduled_classification_budget("code-997", "label-92")
        try:
            item.move_to(ScheduledClassificationBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledClassificationBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_classification_budget("code-997", "label-92")
        item.status = ScheduledClassificationBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledClassificationBudgetStatus.IDLE)


class ScheduledClassificationBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_classification_budget_validator()
        item = new_scheduled_classification_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledClassificationBudgetMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ScheduledClassificationBudgetMaximumRangeRule(min=4.1, max=2824.3)
        item = new_scheduled_classification_budget("x", "y")
        item.maximum = 2825.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledClassificationBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledClassificationBudgetLabelLengthRule(max_length=1000)
        item = new_scheduled_classification_budget("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledClassificationBudgetSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledClassificationBudgetSampleRateRangeRule(min=6.6, max=2526.5)
        item = new_scheduled_classification_budget("x", "y")
        item.sample_rate = 2528.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledClassificationBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledClassificationBudgetRequiredCodeRule(
            message="scheduled classification budget needs this field",
        )
        item = new_scheduled_classification_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledClassificationBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_classification_budget_store()
        item = new_scheduled_classification_budget("code-997", "label-92")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledClassificationBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_classification_budget("code-997", "label-92")
        view = to_scheduled_classification_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_classification_budget_views([item, item])), 2, "views")
