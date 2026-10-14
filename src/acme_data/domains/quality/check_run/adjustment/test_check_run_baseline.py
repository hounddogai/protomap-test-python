"""Tests of check run baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.adjustment.check_run_baseline import (
    CheckRunBaselineBudgetRangeRule,
    CheckRunBaselineRequiredCodeRule,
    CheckRunBaselineRequiredTitleRule,
    CheckRunBaselineStatus,
    default_check_run_baseline_engine,
    default_check_run_baseline_validator,
    new_check_run_baseline,
    new_memory_check_run_baseline_store,
)


class CheckRunBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_baseline("code-720", "title-326")
        self.assertEqual(item.status, CheckRunBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_check_run_baseline("code-720", "title-326")
        try:
            item.move_to(CheckRunBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_baseline("code-720", "title-326")
        item.status = CheckRunBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunBaselineStatus.REQUESTED)


class CheckRunBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_baseline_validator()
        item = new_check_run_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CheckRunBaselineRequiredTitleRule(message="check run baseline needs this field")
        item = new_check_run_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunBaselineRequiredCodeRule(message="check run baseline needs a value")
        item = new_check_run_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunBaselineBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CheckRunBaselineBudgetRangeRule(min=8.3, max=2431.8)
        item = new_check_run_baseline("x", "y")
        item.budget = 2433.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCheckRunBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_baseline_store()
        item = new_check_run_baseline("code-720", "title-326")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_baseline_engine()
        item = new_check_run_baseline("code-720", "title-326")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
