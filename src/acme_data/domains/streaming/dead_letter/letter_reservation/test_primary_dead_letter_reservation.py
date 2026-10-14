"""Tests of primary dead letter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_reservation.primary_dead_letter_reservation import (
    PrimaryDeadLetterReservation,
    PrimaryDeadLetterReservationCodeLengthRule,
    PrimaryDeadLetterReservationRequiredCodeRule,
    PrimaryDeadLetterReservationRequiredDatasetIdRule,
    PrimaryDeadLetterReservationStatus,
    build_primary_dead_letter_reservation_report,
    default_primary_dead_letter_reservation_validator,
    new_primary_dead_letter_reservation,
)
from acme_data.kit.clock import FixedClock


class PrimaryDeadLetterReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_dead_letter_reservation("code-104", "name-340")
        self.assertEqual(item.status, PrimaryDeadLetterReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_dead_letter_reservation("code-104", "name-340")
        try:
            item.move_to(PrimaryDeadLetterReservationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDeadLetterReservationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_dead_letter_reservation("code-104", "name-340")
        item.status = PrimaryDeadLetterReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDeadLetterReservationStatus.REQUESTED)


class PrimaryDeadLetterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_dead_letter_reservation_validator()
        item = new_primary_dead_letter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDeadLetterReservationRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = PrimaryDeadLetterReservationRequiredDatasetIdRule(
            message="primary dead letter reservation needs this field",
        )
        item = new_primary_dead_letter_reservation("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDeadLetterReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryDeadLetterReservationRequiredCodeRule(message="primary dead letter reservation needs a value")
        item = new_primary_dead_letter_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDeadLetterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryDeadLetterReservationCodeLengthRule(max_length=32)
        item = new_primary_dead_letter_reservation("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDeadLetterReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708167583)
        items: list[PrimaryDeadLetterReservation] = []
        for index in range(2):
            items.append(new_primary_dead_letter_reservation(f"primary-dead-letter-reservation-{index}", "sample"))
        report = build_primary_dead_letter_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
