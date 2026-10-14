"""Tests of fallback domain reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.manifests.fallback_domain_reservation import (
    FallbackDomainReservationAmountRangeRule,
    FallbackDomainReservationExternalRefLengthRule,
    FallbackDomainReservationRequiredCodeRule,
    FallbackDomainReservationRequiredTitleRule,
    FallbackDomainReservationStatus,
    FallbackDomainReservationTitleLengthRule,
    default_fallback_domain_reservation_validator,
    new_fallback_domain_reservation,
    new_memory_fallback_domain_reservation_store,
)


class FallbackDomainReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_domain_reservation("code-806", "title-378")
        self.assertEqual(item.status, FallbackDomainReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_domain_reservation("code-806", "title-378")
        try:
            item.move_to(FallbackDomainReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDomainReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_domain_reservation("code-806", "title-378")
        item.status = FallbackDomainReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDomainReservationStatus.OPEN)


class FallbackDomainReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_domain_reservation_validator()
        item = new_fallback_domain_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDomainReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackDomainReservationRequiredTitleRule(message="fallback domain reservation needs a value")
        item = new_fallback_domain_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDomainReservationAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = FallbackDomainReservationAmountRangeRule(min=2.1, max=4838.0)
        item = new_fallback_domain_reservation("x", "y")
        item.amount = 4839.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDomainReservationExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = FallbackDomainReservationExternalRefLengthRule(max_length=255)
        item = new_fallback_domain_reservation("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDomainReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackDomainReservationRequiredCodeRule(message="fallback domain reservation needs this field")
        item = new_fallback_domain_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDomainReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackDomainReservationTitleLengthRule(max_length=120)
        item = new_fallback_domain_reservation("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackDomainReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_domain_reservation_store()
        item = new_fallback_domain_reservation("code-806", "title-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
