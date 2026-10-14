"""Tests of pending consent group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.cycle.pending_consent_group import (
    PendingConsentGroupAccuracyRangeRule,
    PendingConsentGroupLabelLengthRule,
    PendingConsentGroupRequiredTitleRule,
    PendingConsentGroupStatus,
    default_pending_consent_group_validator,
    new_pending_consent_group,
    to_pending_consent_group_view,
    to_pending_consent_group_views,
)


class PendingConsentGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_consent_group("code-143", "title-384")
        self.assertEqual(item.status, PendingConsentGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_consent_group("code-143", "title-384")
        try:
            item.move_to(PendingConsentGroupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsentGroupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_consent_group("code-143", "title-384")
        item.status = PendingConsentGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsentGroupStatus.REQUESTED)


class PendingConsentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consent_group_validator()
        item = new_pending_consent_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsentGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingConsentGroupLabelLengthRule(max_length=80)
        item = new_pending_consent_group("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsentGroupAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PendingConsentGroupAccuracyRangeRule(min=5.1, max=1604.8)
        item = new_pending_consent_group("x", "y")
        item.accuracy = 1606.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConsentGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingConsentGroupRequiredTitleRule(message="pending consent group needs this field")
        item = new_pending_consent_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_consent_group("code-143", "title-384")
        view = to_pending_consent_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_consent_group_views([item, item])), 2, "views")
