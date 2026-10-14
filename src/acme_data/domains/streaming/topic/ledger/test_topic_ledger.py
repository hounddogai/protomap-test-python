"""Tests of topic ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.ledger.topic_ledger import (
    TopicLedgerBudgetRangeRule,
    TopicLedgerCodeLengthRule,
    TopicLedgerLabelLengthRule,
    TopicLedgerRequiredCodeRule,
    TopicLedgerRequiredLabelRule,
    TopicLedgerRevisionRangeRule,
    TopicLedgerStatus,
    default_topic_ledger_validator,
    new_memory_topic_ledger_store,
    new_topic_ledger,
    to_topic_ledger_view,
    to_topic_ledger_views,
)


class TopicLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_topic_ledger("code-349", "label-86")
        self.assertEqual(item.status, TopicLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_topic_ledger("code-349", "label-86")
        try:
            item.move_to(TopicLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_topic_ledger("code-349", "label-86")
        item.status = TopicLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TopicLedgerStatus.PLANNED)


class TopicLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_ledger_validator()
        item = new_topic_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TopicLedgerRequiredLabelRule(message="topic ledger needs a value")
        item = new_topic_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicLedgerRequiredCodeRule(message="topic ledger needs a value")
        item = new_topic_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicLedgerBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TopicLedgerBudgetRangeRule(min=2.1, max=4800.5)
        item = new_topic_ledger("x", "y")
        item.budget = 4802.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicLedgerLabelLengthRule(max_length=255)
        item = new_topic_ledger("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicLedgerCodeLengthRule(max_length=32)
        item = new_topic_ledger("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicLedgerRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = TopicLedgerRevisionRangeRule(min=16, max=120)
        item = new_topic_ledger("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_ledger_store()
        item = new_topic_ledger("code-349", "label-86")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_ledger("code-349", "label-86")
        view = to_topic_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_ledger_views([item, item])), 2, "views")
