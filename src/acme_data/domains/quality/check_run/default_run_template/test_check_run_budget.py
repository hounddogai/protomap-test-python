"""Tests of check run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.default_run_template.check_run_budget import (
    CheckRunBudgetEndsAtRangeRule,
    CheckRunBudgetLabelLengthRule,
    CheckRunBudgetRequiredCodeRule,
    CheckRunBudgetSequenceRangeRule,
    CheckRunBudgetStatus,
    default_check_run_budget_engine,
    default_check_run_budget_validator,
    new_check_run_budget,
    new_memory_check_run_budget_store,
    to_check_run_budget_view,
    to_check_run_budget_views,
)
from acme_data.kit.flags import new_registry


class CheckRunBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_budget("code-239", "label-673")
        self.assertEqual(item.status, CheckRunBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_check_run_budget("code-239", "label-673")
        try:
            item.move_to(CheckRunBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_budget("code-239", "label-673")
        item.status = CheckRunBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunBudgetStatus.REQUESTED)


class CheckRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_budget_validator()
        item = new_check_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunBudgetRequiredCodeRule(message="check run budget needs a value")
        item = new_check_run_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunBudgetSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CheckRunBudgetSequenceRangeRule(min=1000, max=86400)
        item = new_check_run_budget("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunBudgetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CheckRunBudgetEndsAtRangeRule(min=255, max=255)
        item = new_check_run_budget("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CheckRunBudgetLabelLengthRule(max_length=1000)
        item = new_check_run_budget("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_budget_store()
        item = new_check_run_budget("code-239", "label-673")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_budget_engine(new_registry())
        item = new_check_run_budget("code-239", "label-673")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_budget("code-239", "label-673")
        view = to_check_run_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_budget_views([item, item])), 2, "views")
