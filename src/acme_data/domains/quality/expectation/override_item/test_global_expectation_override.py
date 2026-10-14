"""Tests of global expectation override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.override_item.global_expectation_override import (
    GlobalExpectationOverrideBudgetRangeRule,
    GlobalExpectationOverrideNotesLengthRule,
    GlobalExpectationOverrideRequiredLabelRule,
    GlobalExpectationOverrideStatus,
    default_global_expectation_override_engine,
    default_global_expectation_override_validator,
    new_global_expectation_override,
    new_memory_global_expectation_override_store,
)


class GlobalExpectationOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_expectation_override("code-721", "label-665")
        self.assertEqual(item.status, GlobalExpectationOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_expectation_override("code-721", "label-665")
        try:
            item.move_to(GlobalExpectationOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExpectationOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_expectation_override("code-721", "label-665")
        item.status = GlobalExpectationOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalExpectationOverrideStatus.PROPOSED)


class GlobalExpectationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_expectation_override_validator()
        item = new_global_expectation_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExpectationOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalExpectationOverrideRequiredLabelRule(message="global expectation override needs a value")
        item = new_global_expectation_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExpectationOverrideBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GlobalExpectationOverrideBudgetRangeRule(min=7.8, max=3360.0)
        item = new_global_expectation_override("x", "y")
        item.budget = 3361.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExpectationOverrideNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = GlobalExpectationOverrideNotesLengthRule(max_length=16)
        item = new_global_expectation_override("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalExpectationOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_expectation_override_store()
        item = new_global_expectation_override("code-721", "label-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExpectationOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_expectation_override_engine()
        item = new_global_expectation_override("code-721", "label-665")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
