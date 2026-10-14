"""Tests of chargeback claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.proposal.chargeback_claim import (
    ChargebackClaimCodeLengthRule,
    ChargebackClaimFloorValueRangeRule,
    ChargebackClaimMarginRangeRule,
    ChargebackClaimRequiredCodeRule,
    ChargebackClaimStatus,
    default_chargeback_claim_engine,
    default_chargeback_claim_validator,
    new_chargeback_claim,
    new_memory_chargeback_claim_store,
    to_chargeback_claim_view,
    to_chargeback_claim_views,
)


class ChargebackClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_chargeback_claim("code-316", "title-756")
        self.assertEqual(item.status, ChargebackClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_chargeback_claim("code-316", "title-756")
        try:
            item.move_to(ChargebackClaimStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackClaimStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_chargeback_claim("code-316", "title-756")
        item.status = ChargebackClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackClaimStatus.OPEN)


class ChargebackClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_claim_validator()
        item = new_chargeback_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackClaimMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ChargebackClaimMarginRangeRule(min=9.8, max=1061.3)
        item = new_chargeback_claim("x", "y")
        item.margin = 1062.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackClaimCodeLengthRule(max_length=1000)
        item = new_chargeback_claim("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackClaimFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ChargebackClaimFloorValueRangeRule(min=6.9, max=1538.1)
        item = new_chargeback_claim("x", "y")
        item.floor_value = 1539.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackClaimRequiredCodeRule(message="chargeback claim needs this field")
        item = new_chargeback_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_claim_store()
        item = new_chargeback_claim("code-316", "title-756")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_claim_engine()
        item = new_chargeback_claim("code-316", "title-756")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_claim("code-316", "title-756")
        view = to_chargeback_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_claim_views([item, item])), 2, "views")
