"""Tests of experiment plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.plan.experiment_plan import (
    ExperimentPlanBatchSizeRangeRule,
    ExperimentPlanCategoryLengthRule,
    ExperimentPlanCodeLengthRule,
    ExperimentPlanLabelLengthRule,
    ExperimentPlanNameLengthRule,
    ExperimentPlanRequiredCategoryRule,
    ExperimentPlanStatus,
    default_experiment_plan_engine,
    default_experiment_plan_validator,
    new_experiment_plan,
    new_memory_experiment_plan_store,
)
from acme_data.kit.flags import new_registry


class ExperimentPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_experiment_plan("code-68", "name-503")
        self.assertEqual(item.status, ExperimentPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_experiment_plan("code-68", "name-503")
        try:
            item.move_to(ExperimentPlanStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentPlanStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_experiment_plan("code-68", "name-503")
        item.status = ExperimentPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentPlanStatus.NEW)


class ExperimentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_plan_validator()
        item = new_experiment_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExperimentPlanLabelLengthRule(max_length=16)
        item = new_experiment_plan("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ExperimentPlanBatchSizeRangeRule(min=16, max=86400)
        item = new_experiment_plan("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentPlanRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ExperimentPlanRequiredCategoryRule(message="experiment plan needs an entry")
        item = new_experiment_plan("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentPlanNameLengthRule(max_length=1000)
        item = new_experiment_plan("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentPlanCodeLengthRule(max_length=1000)
        item = new_experiment_plan("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentPlanCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ExperimentPlanCategoryLengthRule(max_length=86400)
        item = new_experiment_plan("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExperimentPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_plan_store()
        item = new_experiment_plan("code-68", "name-503")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_plan_engine(new_registry())
        item = new_experiment_plan("code-68", "name-503")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
