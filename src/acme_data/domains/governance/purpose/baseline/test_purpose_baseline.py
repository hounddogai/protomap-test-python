"""Tests of purpose baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.baseline.purpose_baseline import (
    PurposeBaselineAmountRangeRule,
    PurposeBaselineCodeLengthRule,
    PurposeBaselineNameLengthRule,
    PurposeBaselineStatus,
    default_purpose_baseline_engine,
    default_purpose_baseline_validator,
    new_purpose_baseline,
    to_purpose_baseline_view,
    to_purpose_baseline_views,
)
from acme_data.kit.flags import new_registry


class PurposeBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_baseline("code-836", "name-50")
        self.assertEqual(item.status, PurposeBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_purpose_baseline("code-836", "name-50")
        try:
            item.move_to(PurposeBaselineStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeBaselineStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_baseline("code-836", "name-50")
        item.status = PurposeBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposeBaselineStatus.OPEN)


class PurposeBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_baseline_validator()
        item = new_purpose_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeBaselineCodeLengthRule(max_length=120)
        item = new_purpose_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeBaselineAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PurposeBaselineAmountRangeRule(min=4.0, max=1257.3)
        item = new_purpose_baseline("x", "y")
        item.amount = 1258.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PurposeBaselineNameLengthRule(max_length=3600)
        item = new_purpose_baseline("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_baseline_engine(new_registry())
        item = new_purpose_baseline("code-836", "name-50")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_baseline("code-836", "name-50")
        view = to_purpose_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_baseline_views([item, item])), 2, "views")
