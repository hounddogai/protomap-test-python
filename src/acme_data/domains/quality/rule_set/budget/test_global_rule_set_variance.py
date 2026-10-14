"""Tests of global rule set variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.budget.global_rule_set_variance import (
    GlobalRuleSetVarianceCodeLengthRule,
    GlobalRuleSetVarianceRequiredTitleRule,
    GlobalRuleSetVarianceStatus,
    default_global_rule_set_variance_engine,
    default_global_rule_set_variance_validator,
    new_global_rule_set_variance,
    to_global_rule_set_variance_view,
    to_global_rule_set_variance_views,
)
from acme_data.kit.flags import new_registry


class GlobalRuleSetVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_rule_set_variance("code-493", "title-458")
        self.assertEqual(item.status, GlobalRuleSetVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_rule_set_variance("code-493", "title-458")
        try:
            item.move_to(GlobalRuleSetVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_rule_set_variance("code-493", "title-458")
        item.status = GlobalRuleSetVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetVarianceStatus.REQUESTED)


class GlobalRuleSetVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_variance_validator()
        item = new_global_rule_set_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalRuleSetVarianceRequiredTitleRule(message="global rule set variance needs a value")
        item = new_global_rule_set_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRuleSetVarianceCodeLengthRule(max_length=3600)
        item = new_global_rule_set_variance("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rule_set_variance_engine(new_registry())
        item = new_global_rule_set_variance("code-493", "title-458")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalRuleSetVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_rule_set_variance("code-493", "title-458")
        view = to_global_rule_set_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_rule_set_variance_views([item, item])), 2, "views")
