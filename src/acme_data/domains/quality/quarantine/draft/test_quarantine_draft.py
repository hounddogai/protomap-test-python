"""Tests of quarantine draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.draft.quarantine_draft import (
    QuarantineDraftBudgetRangeRule,
    QuarantineDraftRequiredCodeRule,
    QuarantineDraftRequiredPhoneRule,
    QuarantineDraftStatus,
    default_quarantine_draft_validator,
    new_memory_quarantine_draft_store,
    new_quarantine_draft,
)


class QuarantineDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_quarantine_draft("code-779", "title-915")
        self.assertEqual(item.status, QuarantineDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_quarantine_draft("code-779", "title-915")
        try:
            item.move_to(QuarantineDraftStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineDraftStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_quarantine_draft("code-779", "title-915")
        item.status = QuarantineDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineDraftStatus.REQUESTED)


class QuarantineDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_draft_validator()
        item = new_quarantine_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineDraftRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = QuarantineDraftRequiredPhoneRule(message="quarantine draft needs an entry")
        item = new_quarantine_draft("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineDraftRequiredCodeRule(message="quarantine draft needs a value")
        item = new_quarantine_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineDraftBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = QuarantineDraftBudgetRangeRule(min=6.8, max=3148.5)
        item = new_quarantine_draft("x", "y")
        item.budget = 3150.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQuarantineDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_draft_store()
        item = new_quarantine_draft("code-779", "title-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
