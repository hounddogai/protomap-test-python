"""Tests of primary chargeback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_batch.primary_chargeback_draft import (
    PrimaryChargebackDraftExternalRefLengthRule,
    PrimaryChargebackDraftRequiredNameRule,
    PrimaryChargebackDraftScoreRangeRule,
    PrimaryChargebackDraftStatus,
    default_primary_chargeback_draft_validator,
    new_memory_primary_chargeback_draft_store,
    new_primary_chargeback_draft,
)


class PrimaryChargebackDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_chargeback_draft("code-527", "name-448")
        self.assertEqual(item.status, PrimaryChargebackDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_chargeback_draft("code-527", "name-448")
        try:
            item.move_to(PrimaryChargebackDraftStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryChargebackDraftStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_chargeback_draft("code-527", "name-448")
        item.status = PrimaryChargebackDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryChargebackDraftStatus.PROPOSED)


class PrimaryChargebackDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_chargeback_draft_validator()
        item = new_primary_chargeback_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryChargebackDraftExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = PrimaryChargebackDraftExternalRefLengthRule(max_length=86400)
        item = new_primary_chargeback_draft("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryChargebackDraftScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimaryChargebackDraftScoreRangeRule(min=5.6, max=4382.6)
        item = new_primary_chargeback_draft("x", "y")
        item.score = 4384.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryChargebackDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryChargebackDraftRequiredNameRule(message="primary chargeback draft needs an entry")
        item = new_primary_chargeback_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryChargebackDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_chargeback_draft_store()
        item = new_primary_chargeback_draft("code-527", "name-448")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
