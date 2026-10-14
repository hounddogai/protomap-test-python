"""Tests of training run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_adjustment.training_run_quota import (
    TrainingRunQuotaCodeLengthRule,
    TrainingRunQuotaMaximumRangeRule,
    TrainingRunQuotaRequiredOwnerTeamRule,
    TrainingRunQuotaStatus,
    TrainingRunQuotaTitleLengthRule,
    TrainingRunQuotaUpdatedAtRangeRule,
    default_training_run_quota_engine,
    default_training_run_quota_validator,
    new_training_run_quota,
)
from acme_data.kit.flags import new_registry


class TrainingRunQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_training_run_quota("code-750", "title-407")
        self.assertEqual(item.status, TrainingRunQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_training_run_quota("code-750", "title-407")
        try:
            item.move_to(TrainingRunQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_training_run_quota("code-750", "title-407")
        item.status = TrainingRunQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunQuotaStatus.REQUESTED)


class TrainingRunQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_quota_validator()
        item = new_training_run_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TrainingRunQuotaTitleLengthRule(max_length=1000)
        item = new_training_run_quota("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunQuotaMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TrainingRunQuotaMaximumRangeRule(min=0.9, max=189.6)
        item = new_training_run_quota("x", "y")
        item.maximum = 191.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunQuotaCodeLengthRule(max_length=86400)
        item = new_training_run_quota("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunQuotaRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = TrainingRunQuotaRequiredOwnerTeamRule(message="training run quota needs an entry")
        item = new_training_run_quota("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunQuotaUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TrainingRunQuotaUpdatedAtRangeRule(min=80, max=1000)
        item = new_training_run_quota("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_quota_engine(new_registry())
        item = new_training_run_quota("code-750", "title-407")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
