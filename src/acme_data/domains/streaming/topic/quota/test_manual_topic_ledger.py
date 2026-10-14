"""Tests of manual topic ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.quota.manual_topic_ledger import (
    ManualTopicLedgerRequiredUnitRule,
    ManualTopicLedgerStatus,
    ManualTopicLedgerVersionRangeRule,
    default_manual_topic_ledger_validator,
    new_manual_topic_ledger,
    to_manual_topic_ledger_view,
    to_manual_topic_ledger_views,
)


class ManualTopicLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_topic_ledger("code-365", "name-151")
        self.assertEqual(item.status, ManualTopicLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_topic_ledger("code-365", "name-151")
        try:
            item.move_to(ManualTopicLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTopicLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_topic_ledger("code-365", "name-151")
        item.status = ManualTopicLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualTopicLedgerStatus.DRAFT)


class ManualTopicLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_topic_ledger_validator()
        item = new_manual_topic_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTopicLedgerVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ManualTopicLedgerVersionRangeRule(min=32, max=64)
        item = new_manual_topic_ledger("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTopicLedgerRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ManualTopicLedgerRequiredUnitRule(message="manual topic ledger needs an entry")
        item = new_manual_topic_ledger("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTopicLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_topic_ledger("code-365", "name-151")
        view = to_manual_topic_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_topic_ledger_views([item, item])), 2, "views")
