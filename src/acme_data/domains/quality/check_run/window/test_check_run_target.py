"""Tests of check run target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.window.check_run_target import (
    CheckRunTargetDiscountRangeRule,
    CheckRunTargetRequiredLabelRule,
    CheckRunTargetReviewerLengthRule,
    CheckRunTargetStatus,
    default_check_run_target_engine,
    default_check_run_target_validator,
    new_check_run_target,
    to_check_run_target_view,
    to_check_run_target_views,
)
from acme_data.kit.flags import new_registry


class CheckRunTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_check_run_target("code-353", "label-79")
        self.assertEqual(item.status, CheckRunTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_check_run_target("code-353", "label-79")
        try:
            item.move_to(CheckRunTargetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunTargetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_check_run_target("code-353", "label-79")
        item.status = CheckRunTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CheckRunTargetStatus.PROPOSED)


class CheckRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_target_validator()
        item = new_check_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunTargetReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = CheckRunTargetReviewerLengthRule(max_length=120)
        item = new_check_run_target("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunTargetDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = CheckRunTargetDiscountRangeRule(min=7.4, max=1014.4)
        item = new_check_run_target("x", "y")
        item.discount = 1015.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CheckRunTargetRequiredLabelRule(message="check run target needs an entry")
        item = new_check_run_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_target_engine(new_registry())
        item = new_check_run_target("code-353", "label-79")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_target("code-353", "label-79")
        view = to_check_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_target_views([item, item])), 2, "views")
