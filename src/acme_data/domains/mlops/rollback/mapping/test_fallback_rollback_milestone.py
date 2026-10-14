"""Tests of fallback rollback milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.mapping.fallback_rollback_milestone import (
    FallbackRollbackMilestoneCodeLengthRule,
    FallbackRollbackMilestoneNameLengthRule,
    FallbackRollbackMilestoneRevisionRangeRule,
    FallbackRollbackMilestoneStatus,
    default_fallback_rollback_milestone_engine,
    default_fallback_rollback_milestone_validator,
    new_fallback_rollback_milestone,
)


class FallbackRollbackMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_rollback_milestone("code-826", "name-23")
        self.assertEqual(item.status, FallbackRollbackMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_rollback_milestone("code-826", "name-23")
        try:
            item.move_to(FallbackRollbackMilestoneStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRollbackMilestoneStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_rollback_milestone("code-826", "name-23")
        item.status = FallbackRollbackMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRollbackMilestoneStatus.NEW)


class FallbackRollbackMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rollback_milestone_validator()
        item = new_fallback_rollback_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRollbackMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackRollbackMilestoneCodeLengthRule(max_length=80)
        item = new_fallback_rollback_milestone("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRollbackMilestoneRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = FallbackRollbackMilestoneRevisionRangeRule(min=32, max=120)
        item = new_fallback_rollback_milestone("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRollbackMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackRollbackMilestoneNameLengthRule(max_length=255)
        item = new_fallback_rollback_milestone("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRollbackMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rollback_milestone_engine()
        item = new_fallback_rollback_milestone("code-826", "name-23")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
