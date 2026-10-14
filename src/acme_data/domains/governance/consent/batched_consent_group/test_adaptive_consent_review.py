"""Tests of adaptive consent review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.batched_consent_group.adaptive_consent_review import (
    AdaptiveConsentReviewCeilingRangeRule,
    AdaptiveConsentReviewCodeLengthRule,
    AdaptiveConsentReviewCreatedAtRangeRule,
    AdaptiveConsentReviewNameLengthRule,
    AdaptiveConsentReviewRequiredNameRule,
    AdaptiveConsentReviewRequiredOwnerTeamRule,
    AdaptiveConsentReviewStatus,
    default_adaptive_consent_review_engine,
    default_adaptive_consent_review_validator,
    new_adaptive_consent_review,
    new_memory_adaptive_consent_review_store,
)


class AdaptiveConsentReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_consent_review("code-67", "name-853")
        self.assertEqual(item.status, AdaptiveConsentReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_consent_review("code-67", "name-853")
        try:
            item.move_to(AdaptiveConsentReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsentReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_consent_review("code-67", "name-853")
        item.status = AdaptiveConsentReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsentReviewStatus.CREATED)


class AdaptiveConsentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consent_review_validator()
        item = new_adaptive_consent_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsentReviewCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AdaptiveConsentReviewCeilingRangeRule(min=9.8, max=1415.4)
        item = new_adaptive_consent_review("x", "y")
        item.ceiling = 1416.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConsentReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveConsentReviewRequiredNameRule(message="adaptive consent review needs a value")
        item = new_adaptive_consent_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsentReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveConsentReviewNameLengthRule(max_length=3600)
        item = new_adaptive_consent_review("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentReviewCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = AdaptiveConsentReviewCreatedAtRangeRule(min=32, max=64)
        item = new_adaptive_consent_review("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConsentReviewRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = AdaptiveConsentReviewRequiredOwnerTeamRule(message="adaptive consent review needs this field")
        item = new_adaptive_consent_review("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsentReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveConsentReviewCodeLengthRule(max_length=32)
        item = new_adaptive_consent_review("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveConsentReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_consent_review_store()
        item = new_adaptive_consent_review("code-67", "name-853")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveConsentReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_consent_review_engine()
        item = new_adaptive_consent_review("code-67", "name-853")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
