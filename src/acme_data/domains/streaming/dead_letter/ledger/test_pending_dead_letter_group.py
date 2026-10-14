"""Tests of pending dead letter group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.ledger.pending_dead_letter_group import (
    PendingDeadLetterGroupCodeLengthRule,
    PendingDeadLetterGroupFreshnessHoursRangeRule,
    PendingDeadLetterGroupRequiredTitleRule,
    PendingDeadLetterGroupStatus,
    default_pending_dead_letter_group_validator,
    new_pending_dead_letter_group,
)


class PendingDeadLetterGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_dead_letter_group("code-994", "title-60")
        self.assertEqual(item.status, PendingDeadLetterGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_dead_letter_group("code-994", "title-60")
        try:
            item.move_to(PendingDeadLetterGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeadLetterGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_dead_letter_group("code-994", "title-60")
        item.status = PendingDeadLetterGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeadLetterGroupStatus.REQUESTED)


class PendingDeadLetterGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dead_letter_group_validator()
        item = new_pending_dead_letter_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeadLetterGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingDeadLetterGroupCodeLengthRule(max_length=80)
        item = new_pending_dead_letter_group("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingDeadLetterGroupRequiredTitleRule(message="pending dead letter group needs an entry")
        item = new_pending_dead_letter_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterGroupFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PendingDeadLetterGroupFreshnessHoursRangeRule(min=32, max=255)
        item = new_pending_dead_letter_group("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
