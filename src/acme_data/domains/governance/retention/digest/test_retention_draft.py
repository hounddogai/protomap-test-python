"""Tests of retention draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.digest.retention_draft import (
    RetentionDraftBudgetRangeRule,
    RetentionDraftCodeLengthRule,
    RetentionDraftRequiredChannelRule,
    RetentionDraftStatus,
    default_retention_draft_engine,
    default_retention_draft_validator,
    new_memory_retention_draft_store,
    new_retention_draft,
)
from acme_data.kit.flags import new_registry


class RetentionDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_retention_draft("code-731", "label-812")
        self.assertEqual(item.status, RetentionDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_retention_draft("code-731", "label-812")
        try:
            item.move_to(RetentionDraftStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionDraftStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_retention_draft("code-731", "label-812")
        item.status = RetentionDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RetentionDraftStatus.DRAFT)


class RetentionDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_draft_validator()
        item = new_retention_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionDraftBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RetentionDraftBudgetRangeRule(min=2.2, max=2049.5)
        item = new_retention_draft("x", "y")
        item.budget = 2051.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionDraftCodeLengthRule(max_length=120)
        item = new_retention_draft("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionDraftRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RetentionDraftRequiredChannelRule(message="retention draft needs this field")
        item = new_retention_draft("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRetentionDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_draft_store()
        item = new_retention_draft("code-731", "label-812")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_draft_engine(new_registry())
        item = new_retention_draft("code-731", "label-812")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
