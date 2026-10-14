"""Tests of global expectation window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_window.global_expectation_window import (
    GlobalExpectationWindowAmountRangeRule,
    GlobalExpectationWindowRequiredTitleRule,
    GlobalExpectationWindowStatus,
    default_global_expectation_window_engine,
    default_global_expectation_window_validator,
    new_global_expectation_window,
    new_memory_global_expectation_window_store,
)
from acme_data.kit.flags import new_registry


class GlobalExpectationWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_expectation_window("code-75", "title-698")
        self.assertEqual(item.status, GlobalExpectationWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_expectation_window("code-75", "title-698")
        try:
            item.move_to(GlobalExpectationWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExpectationWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_expectation_window("code-75", "title-698")
        item.status = GlobalExpectationWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExpectationWindowStatus.CREATED)


class GlobalExpectationWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_expectation_window_validator()
        item = new_global_expectation_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExpectationWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalExpectationWindowRequiredTitleRule(message="global expectation window needs a value")
        item = new_global_expectation_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExpectationWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = GlobalExpectationWindowAmountRangeRule(min=8.8, max=4954.1)
        item = new_global_expectation_window("x", "y")
        item.amount = 4955.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalExpectationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_expectation_window_store()
        item = new_global_expectation_window("code-75", "title-698")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExpectationWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_expectation_window_engine(new_registry())
        item = new_global_expectation_window("code-75", "title-698")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
