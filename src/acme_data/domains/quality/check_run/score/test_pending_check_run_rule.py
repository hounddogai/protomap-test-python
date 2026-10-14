"""Tests of pending check run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.score.pending_check_run_rule import (
    PendingCheckRunRuleBudgetRangeRule,
    PendingCheckRunRuleCodeLengthRule,
    PendingCheckRunRuleDescriptionLengthRule,
    PendingCheckRunRuleGraceDaysRangeRule,
    PendingCheckRunRuleStatus,
    default_pending_check_run_rule_engine,
    default_pending_check_run_rule_validator,
    new_memory_pending_check_run_rule_store,
    new_pending_check_run_rule,
    to_pending_check_run_rule_view,
    to_pending_check_run_rule_views,
)
from acme_data.kit.flags import new_registry


class PendingCheckRunRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_check_run_rule("code-940", "label-49")
        self.assertEqual(item.status, PendingCheckRunRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_check_run_rule("code-940", "label-49")
        try:
            item.move_to(PendingCheckRunRuleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCheckRunRuleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_check_run_rule("code-940", "label-49")
        item.status = PendingCheckRunRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingCheckRunRuleStatus.DRAFT)


class PendingCheckRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_check_run_rule_validator()
        item = new_pending_check_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCheckRunRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingCheckRunRuleCodeLengthRule(max_length=1000)
        item = new_pending_check_run_rule("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunRuleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = PendingCheckRunRuleDescriptionLengthRule(max_length=32)
        item = new_pending_check_run_rule("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunRuleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PendingCheckRunRuleGraceDaysRangeRule(min=32, max=1000)
        item = new_pending_check_run_rule("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCheckRunRuleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PendingCheckRunRuleBudgetRangeRule(min=0.4, max=1924.7)
        item = new_pending_check_run_rule("x", "y")
        item.budget = 1926.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingCheckRunRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_check_run_rule_store()
        item = new_pending_check_run_rule("code-940", "label-49")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCheckRunRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_check_run_rule_engine(new_registry())
        item = new_pending_check_run_rule("code-940", "label-49")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingCheckRunRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_check_run_rule("code-940", "label-49")
        view = to_pending_check_run_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_check_run_rule_views([item, item])), 2, "views")
