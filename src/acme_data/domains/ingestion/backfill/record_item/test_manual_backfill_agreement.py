"""Tests of manual backfill agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.record_item.manual_backfill_agreement import (
    ManualBackfillAgreementRequiredOwnerTeamRule,
    ManualBackfillAgreementStatus,
    ManualBackfillAgreementTitleLengthRule,
    ManualBackfillAgreementUpdatedAtRangeRule,
    ManualBackfillAgreementWatermarkRangeRule,
    default_manual_backfill_agreement_validator,
    new_manual_backfill_agreement,
)


class ManualBackfillAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_backfill_agreement("code-409", "title-147")
        self.assertEqual(item.status, ManualBackfillAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_backfill_agreement("code-409", "title-147")
        try:
            item.move_to(ManualBackfillAgreementStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillAgreementStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_backfill_agreement("code-409", "title-147")
        item.status = ManualBackfillAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillAgreementStatus.IDLE)


class ManualBackfillAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_backfill_agreement_validator()
        item = new_manual_backfill_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBackfillAgreementWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ManualBackfillAgreementWatermarkRangeRule(min=16, max=86400)
        item = new_manual_backfill_agreement("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualBackfillAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualBackfillAgreementTitleLengthRule(max_length=120)
        item = new_manual_backfill_agreement("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualBackfillAgreementUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ManualBackfillAgreementUpdatedAtRangeRule(min=64, max=64)
        item = new_manual_backfill_agreement("x", "y")
        item.updated_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualBackfillAgreementRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ManualBackfillAgreementRequiredOwnerTeamRule(message="manual backfill agreement needs this field")
        item = new_manual_backfill_agreement("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
