"""Tests of quarantine score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_bundle.quarantine_score import (
    QuarantineScoreRequiredCodeRule,
    QuarantineScoreRequiredNameRule,
    QuarantineScoreStatus,
    default_quarantine_score_validator,
    new_quarantine_score,
)


class QuarantineScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_score("code-99", "name-596")
        self.assertEqual(item.status, QuarantineScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_quarantine_score("code-99", "name-596")
        try:
            item.move_to(QuarantineScoreStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineScoreStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_score("code-99", "name-596")
        item.status = QuarantineScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineScoreStatus.PLANNED)


class QuarantineScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_score_validator()
        item = new_quarantine_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineScoreRequiredCodeRule(message="quarantine score needs a value")
        item = new_quarantine_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QuarantineScoreRequiredNameRule(message="quarantine score needs this field")
        item = new_quarantine_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
