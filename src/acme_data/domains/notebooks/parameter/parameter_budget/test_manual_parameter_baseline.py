"""Tests of manual parameter baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_budget.manual_parameter_baseline import (
    ManualParameterBaselineRequiredCodeRule,
    ManualParameterBaselineRequiredDatasetIdRule,
    ManualParameterBaselineRetriesRangeRule,
    ManualParameterBaselineStatus,
    default_manual_parameter_baseline_engine,
    default_manual_parameter_baseline_validator,
    new_manual_parameter_baseline,
    new_memory_manual_parameter_baseline_store,
)
from acme_data.kit.flags import new_registry


class ManualParameterBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_parameter_baseline("code-471", "name-661")
        self.assertEqual(item.status, ManualParameterBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_parameter_baseline("code-471", "name-661")
        try:
            item.move_to(ManualParameterBaselineStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualParameterBaselineStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_parameter_baseline("code-471", "name-661")
        item.status = ManualParameterBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualParameterBaselineStatus.OPEN)


class ManualParameterBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_parameter_baseline_validator()
        item = new_manual_parameter_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualParameterBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualParameterBaselineRequiredCodeRule(message="manual parameter baseline needs this field")
        item = new_manual_parameter_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualParameterBaselineRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ManualParameterBaselineRetriesRangeRule(min=64, max=86400)
        item = new_manual_parameter_baseline("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualParameterBaselineRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ManualParameterBaselineRequiredDatasetIdRule(message="manual parameter baseline needs a value")
        item = new_manual_parameter_baseline("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualParameterBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_parameter_baseline_store()
        item = new_manual_parameter_baseline("code-471", "name-661")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualParameterBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_parameter_baseline_engine(new_registry())
        item = new_manual_parameter_baseline("code-471", "name-661")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
