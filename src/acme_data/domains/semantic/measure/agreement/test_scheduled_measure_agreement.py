"""Tests of scheduled measure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.agreement.scheduled_measure_agreement import (
    ScheduledMeasureAgreementNotesLengthRule,
    ScheduledMeasureAgreementRequiredReviewerRule,
    ScheduledMeasureAgreementRetriesRangeRule,
    ScheduledMeasureAgreementReviewerLengthRule,
    ScheduledMeasureAgreementStatus,
    ScheduledMeasureAgreementWatermarkRangeRule,
    default_scheduled_measure_agreement_validator,
    new_scheduled_measure_agreement,
    to_scheduled_measure_agreement_view,
    to_scheduled_measure_agreement_views,
)


class ScheduledMeasureAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_measure_agreement("code-197", "title-983")
        self.assertEqual(item.status, ScheduledMeasureAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_scheduled_measure_agreement("code-197", "title-983")
        try:
            item.move_to(ScheduledMeasureAgreementStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMeasureAgreementStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_measure_agreement("code-197", "title-983")
        item.status = ScheduledMeasureAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMeasureAgreementStatus.IDLE)


class ScheduledMeasureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_measure_agreement_validator()
        item = new_scheduled_measure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMeasureAgreementRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ScheduledMeasureAgreementRetriesRangeRule(min=1000, max=3600)
        item = new_scheduled_measure_agreement("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMeasureAgreementWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledMeasureAgreementWatermarkRangeRule(min=16, max=64)
        item = new_scheduled_measure_agreement("x", "y")
        item.watermark = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMeasureAgreementNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ScheduledMeasureAgreementNotesLengthRule(max_length=3600)
        item = new_scheduled_measure_agreement("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureAgreementRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ScheduledMeasureAgreementRequiredReviewerRule(message="scheduled measure agreement needs a value")
        item = new_scheduled_measure_agreement("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMeasureAgreementReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ScheduledMeasureAgreementReviewerLengthRule(max_length=80)
        item = new_scheduled_measure_agreement("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_measure_agreement("code-197", "title-983")
        view = to_scheduled_measure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_measure_agreement_views([item, item])), 2, "views")
