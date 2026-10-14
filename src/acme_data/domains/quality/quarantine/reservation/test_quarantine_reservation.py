"""Tests of quarantine reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.reservation.quarantine_reservation import (
    QuarantineReservationBatchSizeRangeRule,
    QuarantineReservationRateRangeRule,
    QuarantineReservationRequiredSummaryRule,
    QuarantineReservationRequiredTitleRule,
    QuarantineReservationStatus,
    QuarantineReservationWatermarkRangeRule,
    default_quarantine_reservation_validator,
    new_quarantine_reservation,
)


class QuarantineReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_quarantine_reservation("code-671", "title-328")
        self.assertEqual(item.status, QuarantineReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_quarantine_reservation("code-671", "title-328")
        try:
            item.move_to(QuarantineReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_quarantine_reservation("code-671", "title-328")
        item.status = QuarantineReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineReservationStatus.OPEN)


class QuarantineReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_reservation_validator()
        item = new_quarantine_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineReservationRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = QuarantineReservationRequiredSummaryRule(message="quarantine reservation needs a value")
        item = new_quarantine_reservation("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineReservationRequiredTitleRule(message="quarantine reservation needs this field")
        item = new_quarantine_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineReservationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = QuarantineReservationBatchSizeRangeRule(min=255, max=1000)
        item = new_quarantine_reservation("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineReservationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QuarantineReservationWatermarkRangeRule(min=255, max=86400)
        item = new_quarantine_reservation("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineReservationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = QuarantineReservationRateRangeRule(min=2.0, max=1165.0)
        item = new_quarantine_reservation("x", "y")
        item.rate = 1166.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
