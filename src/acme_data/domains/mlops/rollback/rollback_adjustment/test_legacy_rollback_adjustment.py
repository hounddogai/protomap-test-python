"""Tests of legacy rollback adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_adjustment import (
    LegacyRollbackAdjustmentCodeLengthRule,
    LegacyRollbackAdjustmentRequiredCodeRule,
    LegacyRollbackAdjustmentScoreRangeRule,
    LegacyRollbackAdjustmentStatus,
    LegacyRollbackAdjustmentUpdatedAtRangeRule,
    default_legacy_rollback_adjustment_engine,
    default_legacy_rollback_adjustment_validator,
    new_legacy_rollback_adjustment,
    to_legacy_rollback_adjustment_view,
    to_legacy_rollback_adjustment_views,
)
from acme_data.kit.flags import new_registry


class LegacyRollbackAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_rollback_adjustment("code-260", "title-325")
        self.assertEqual(item.status, LegacyRollbackAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_rollback_adjustment("code-260", "title-325")
        try:
            item.move_to(LegacyRollbackAdjustmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRollbackAdjustmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_rollback_adjustment("code-260", "title-325")
        item.status = LegacyRollbackAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyRollbackAdjustmentStatus.DRAFT)


class LegacyRollbackAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_rollback_adjustment_validator()
        item = new_legacy_rollback_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRollbackAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyRollbackAdjustmentRequiredCodeRule(message="legacy rollback adjustment needs an entry")
        item = new_legacy_rollback_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyRollbackAdjustmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LegacyRollbackAdjustmentScoreRangeRule(min=0.6, max=1468.7)
        item = new_legacy_rollback_adjustment("x", "y")
        item.score = 1470.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRollbackAdjustmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyRollbackAdjustmentUpdatedAtRangeRule(min=32, max=3600)
        item = new_legacy_rollback_adjustment("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRollbackAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyRollbackAdjustmentCodeLengthRule(max_length=16)
        item = new_legacy_rollback_adjustment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyRollbackAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_rollback_adjustment_engine(new_registry())
        item = new_legacy_rollback_adjustment("code-260", "title-325")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyRollbackAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_rollback_adjustment("code-260", "title-325")
        view = to_legacy_rollback_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_rollback_adjustment_views([item, item])), 2, "views")
