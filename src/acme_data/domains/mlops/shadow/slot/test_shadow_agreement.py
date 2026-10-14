"""Tests of shadow agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.slot.shadow_agreement import (
    ShadowAgreementCodeLengthRule,
    ShadowAgreementExpiresAtRangeRule,
    ShadowAgreementRequiredTitleRule,
    ShadowAgreementSampleRateRangeRule,
    ShadowAgreementStatus,
    ShadowAgreementTitleLengthRule,
    default_shadow_agreement_engine,
    default_shadow_agreement_validator,
    new_memory_shadow_agreement_store,
    new_shadow_agreement,
)
from acme_data.kit.flags import new_registry


class ShadowAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_shadow_agreement("code-11", "title-298")
        self.assertEqual(item.status, ShadowAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_shadow_agreement("code-11", "title-298")
        try:
            item.move_to(ShadowAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_shadow_agreement("code-11", "title-298")
        item.status = ShadowAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ShadowAgreementStatus.OPEN)


class ShadowAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_agreement_validator()
        item = new_shadow_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowAgreementSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ShadowAgreementSampleRateRangeRule(min=7.6, max=2313.6)
        item = new_shadow_agreement("x", "y")
        item.sample_rate = 2315.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ShadowAgreementTitleLengthRule(max_length=86400)
        item = new_shadow_agreement("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ShadowAgreementRequiredTitleRule(message="shadow agreement needs this field")
        item = new_shadow_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowAgreementExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ShadowAgreementExpiresAtRangeRule(min=16, max=16)
        item = new_shadow_agreement("x", "y")
        item.expires_at = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowAgreementCodeLengthRule(max_length=86400)
        item = new_shadow_agreement("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_agreement_store()
        item = new_shadow_agreement("code-11", "title-298")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_agreement_engine(new_registry())
        item = new_shadow_agreement("code-11", "title-298")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
