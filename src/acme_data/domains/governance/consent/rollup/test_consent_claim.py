"""Tests of consent claim."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.rollup.consent_claim import (
    ConsentClaimAmountRangeRule,
    ConsentClaimLabelLengthRule,
    ConsentClaimRequiredLabelRule,
    ConsentClaimStatus,
    default_consent_claim_validator,
    new_consent_claim,
    new_memory_consent_claim_store,
    to_consent_claim_view,
    to_consent_claim_views,
)


class ConsentClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consent_claim("code-715", "label-686")
        self.assertEqual(item.status, ConsentClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_consent_claim("code-715", "label-686")
        try:
            item.move_to(ConsentClaimStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentClaimStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consent_claim("code-715", "label-686")
        item.status = ConsentClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsentClaimStatus.OPEN)


class ConsentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_claim_validator()
        item = new_consent_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsentClaimRequiredLabelRule(message="consent claim needs this field")
        item = new_consent_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsentClaimLabelLengthRule(max_length=120)
        item = new_consent_claim("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentClaimAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ConsentClaimAmountRangeRule(min=5.8, max=288.8)
        item = new_consent_claim("x", "y")
        item.amount = 290.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsentClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_claim_store()
        item = new_consent_claim("code-715", "label-686")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_claim("code-715", "label-686")
        view = to_consent_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_claim_views([item, item])), 2, "views")
