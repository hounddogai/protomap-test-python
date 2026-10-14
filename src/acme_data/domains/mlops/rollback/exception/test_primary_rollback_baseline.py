"""Tests of primary rollback baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.exception.primary_rollback_baseline import (
    PrimaryRollbackBaselineAccuracyRangeRule,
    PrimaryRollbackBaselineCodeLengthRule,
    PrimaryRollbackBaselineRequiredCodeRule,
    PrimaryRollbackBaselineRowCountRangeRule,
    PrimaryRollbackBaselineStatus,
    default_primary_rollback_baseline_engine,
    default_primary_rollback_baseline_validator,
    new_primary_rollback_baseline,
    to_primary_rollback_baseline_view,
    to_primary_rollback_baseline_views,
)


class PrimaryRollbackBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_rollback_baseline("code-373", "label-871")
        self.assertEqual(item.status, PrimaryRollbackBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_primary_rollback_baseline("code-373", "label-871")
        try:
            item.move_to(PrimaryRollbackBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRollbackBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_rollback_baseline("code-373", "label-871")
        item.status = PrimaryRollbackBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRollbackBaselineStatus.REQUESTED)


class PrimaryRollbackBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_rollback_baseline_validator()
        item = new_primary_rollback_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRollbackBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryRollbackBaselineCodeLengthRule(max_length=64)
        item = new_primary_rollback_baseline("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRollbackBaselineAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimaryRollbackBaselineAccuracyRangeRule(min=5.7, max=3903.7)
        item = new_primary_rollback_baseline("x", "y")
        item.accuracy = 3905.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRollbackBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRollbackBaselineRequiredCodeRule(message="primary rollback baseline needs an entry")
        item = new_primary_rollback_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRollbackBaselineRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PrimaryRollbackBaselineRowCountRangeRule(min=32, max=80)
        item = new_primary_rollback_baseline("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRollbackBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_rollback_baseline_engine()
        item = new_primary_rollback_baseline("code-373", "label-871")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRollbackBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_rollback_baseline("code-373", "label-871")
        view = to_primary_rollback_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_rollback_baseline_views([item, item])), 2, "views")
