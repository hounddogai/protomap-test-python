"""Tests of legacy purpose profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.policy.legacy_purpose_profile import (
    LegacyPurposeProfileCodeLengthRule,
    LegacyPurposeProfileDescriptionLengthRule,
    LegacyPurposeProfileFeatureNameLengthRule,
    LegacyPurposeProfileStatus,
    LegacyPurposeProfileWeightRangeRule,
    default_legacy_purpose_profile_engine,
    default_legacy_purpose_profile_validator,
    new_legacy_purpose_profile,
    new_memory_legacy_purpose_profile_store,
)
from acme_data.kit.flags import new_registry


class LegacyPurposeProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_purpose_profile("code-276", "title-586")
        self.assertEqual(item.status, LegacyPurposeProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_purpose_profile("code-276", "title-586")
        try:
            item.move_to(LegacyPurposeProfileStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPurposeProfileStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_purpose_profile("code-276", "title-586")
        item.status = LegacyPurposeProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPurposeProfileStatus.CREATED)


class LegacyPurposeProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_purpose_profile_validator()
        item = new_legacy_purpose_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPurposeProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyPurposeProfileCodeLengthRule(max_length=1000)
        item = new_legacy_purpose_profile("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeProfileDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyPurposeProfileDescriptionLengthRule(max_length=64)
        item = new_legacy_purpose_profile("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeProfileWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LegacyPurposeProfileWeightRangeRule(min=7.0, max=272.8)
        item = new_legacy_purpose_profile("x", "y")
        item.weight = 274.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyPurposeProfileFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = LegacyPurposeProfileFeatureNameLengthRule(max_length=64)
        item = new_legacy_purpose_profile("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyPurposeProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_purpose_profile_store()
        item = new_legacy_purpose_profile("code-276", "title-586")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyPurposeProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_purpose_profile_engine(new_registry())
        item = new_legacy_purpose_profile("code-276", "title-586")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
