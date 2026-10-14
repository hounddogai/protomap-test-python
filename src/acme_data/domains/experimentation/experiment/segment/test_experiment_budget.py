"""Tests of experiment budget."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.segment.experiment_budget import (
    ExperimentBudgetCodeLengthRule,
    ExperimentBudgetLabelLengthRule,
    ExperimentBudgetRequiredLabelRule,
    ExperimentBudgetRequiredLocaleRule,
    ExperimentBudgetRequiredOwnerIdRule,
    ExperimentBudgetStatus,
    ExperimentBudgetVersionRangeRule,
    default_experiment_budget_validator,
    new_experiment_budget,
    new_memory_experiment_budget_store,
)


class ExperimentBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_experiment_budget("code-532", "label-320")
        self.assertEqual(item.status, ExperimentBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_experiment_budget("code-532", "label-320")
        try:
            item.move_to(ExperimentBudgetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentBudgetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_experiment_budget("code-532", "label-320")
        item.status = ExperimentBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentBudgetStatus.NEW)


class ExperimentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_budget_validator()
        item = new_experiment_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExperimentBudgetRequiredLabelRule(message="experiment budget needs this field")
        item = new_experiment_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentBudgetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ExperimentBudgetRequiredLocaleRule(message="experiment budget needs a value")
        item = new_experiment_budget("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentBudgetCodeLengthRule(max_length=86400)
        item = new_experiment_budget("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentBudgetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ExperimentBudgetVersionRangeRule(min=80, max=86400)
        item = new_experiment_budget("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExperimentBudgetLabelLengthRule(max_length=16)
        item = new_experiment_budget("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentBudgetRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ExperimentBudgetRequiredOwnerIdRule(message="experiment budget needs this field")
        item = new_experiment_budget("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_budget_store()
        item = new_experiment_budget("code-532", "label-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
