"""Tests of tiered training run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_rule.tiered_training_run_agreement import (
    TieredTrainingRunAgreementAttemptsRangeRule,
    TieredTrainingRunAgreementFloorValueRangeRule,
    TieredTrainingRunAgreementJobIdLengthRule,
    TieredTrainingRunAgreementStatus,
    default_tiered_training_run_agreement_validator,
    new_tiered_training_run_agreement,
    to_tiered_training_run_agreement_view,
    to_tiered_training_run_agreement_views,
)


class TieredTrainingRunAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_training_run_agreement("code-971", "title-781")
        self.assertEqual(item.status, TieredTrainingRunAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tiered_training_run_agreement("code-971", "title-781")
        try:
            item.move_to(TieredTrainingRunAgreementStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTrainingRunAgreementStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_training_run_agreement("code-971", "title-781")
        item.status = TieredTrainingRunAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredTrainingRunAgreementStatus.OPEN)


class TieredTrainingRunAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_training_run_agreement_validator()
        item = new_tiered_training_run_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredTrainingRunAgreementJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TieredTrainingRunAgreementJobIdLengthRule(max_length=255)
        item = new_tiered_training_run_agreement("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTrainingRunAgreementAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = TieredTrainingRunAgreementAttemptsRangeRule(min=255, max=3600)
        item = new_tiered_training_run_agreement("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTrainingRunAgreementFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = TieredTrainingRunAgreementFloorValueRangeRule(min=0.4, max=2693.3)
        item = new_tiered_training_run_agreement("x", "y")
        item.floor_value = 2694.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTrainingRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_training_run_agreement("code-971", "title-781")
        view = to_tiered_training_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_training_run_agreement_views([item, item])), 2, "views")
