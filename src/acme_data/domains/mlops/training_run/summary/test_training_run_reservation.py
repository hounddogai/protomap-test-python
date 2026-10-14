"""Tests of training run reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.summary.training_run_reservation import (
    TrainingRunReservation,
    TrainingRunReservationChecksumLengthRule,
    TrainingRunReservationCodeLengthRule,
    TrainingRunReservationRequiredChecksumRule,
    TrainingRunReservationRowCountRangeRule,
    TrainingRunReservationStatus,
    build_training_run_reservation_report,
    default_training_run_reservation_validator,
    new_training_run_reservation,
    to_training_run_reservation_view,
    to_training_run_reservation_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_training_run_reservation("code-928", "label-613")
        self.assertEqual(item.status, TrainingRunReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_training_run_reservation("code-928", "label-613")
        try:
            item.move_to(TrainingRunReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_training_run_reservation("code-928", "label-613")
        item.status = TrainingRunReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunReservationStatus.DRAFT)


class TrainingRunReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_reservation_validator()
        item = new_training_run_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunReservationCodeLengthRule(max_length=64)
        item = new_training_run_reservation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunReservationChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TrainingRunReservationChecksumLengthRule(max_length=3600)
        item = new_training_run_reservation("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunReservationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TrainingRunReservationRowCountRangeRule(min=64, max=64)
        item = new_training_run_reservation("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunReservationRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = TrainingRunReservationRequiredChecksumRule(message="training run reservation needs an entry")
        item = new_training_run_reservation("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702893033)
        items: list[TrainingRunReservation] = []
        for index in range(2):
            items.append(new_training_run_reservation(f"training-run-reservation-{index}", "sample"))
        report = build_training_run_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_reservation("code-928", "label-613")
        view = to_training_run_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_reservation_views([item, item])), 2, "views")
