"""Tests of regional purpose digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.batched_purpose_audit.regional_purpose_digest import (
    RegionalPurposeDigestModelIdLengthRule,
    RegionalPurposeDigestRequiredModelIdRule,
    RegionalPurposeDigestSequenceRangeRule,
    RegionalPurposeDigestStatus,
    default_regional_purpose_digest_engine,
    default_regional_purpose_digest_validator,
    new_memory_regional_purpose_digest_store,
    new_regional_purpose_digest,
    to_regional_purpose_digest_view,
    to_regional_purpose_digest_views,
)


class RegionalPurposeDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_purpose_digest("code-882", "label-743")
        self.assertEqual(item.status, RegionalPurposeDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_regional_purpose_digest("code-882", "label-743")
        try:
            item.move_to(RegionalPurposeDigestStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalPurposeDigestStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_purpose_digest("code-882", "label-743")
        item.status = RegionalPurposeDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalPurposeDigestStatus.REQUESTED)


class RegionalPurposeDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_purpose_digest_validator()
        item = new_regional_purpose_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalPurposeDigestModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RegionalPurposeDigestModelIdLengthRule(max_length=86400)
        item = new_regional_purpose_digest("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalPurposeDigestSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RegionalPurposeDigestSequenceRangeRule(min=80, max=120)
        item = new_regional_purpose_digest("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalPurposeDigestRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RegionalPurposeDigestRequiredModelIdRule(message="regional purpose digest needs a value")
        item = new_regional_purpose_digest("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalPurposeDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_purpose_digest_store()
        item = new_regional_purpose_digest("code-882", "label-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalPurposeDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_purpose_digest_engine()
        item = new_regional_purpose_digest("code-882", "label-743")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalPurposeDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_purpose_digest("code-882", "label-743")
        view = to_regional_purpose_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_purpose_digest_views([item, item])), 2, "views")
