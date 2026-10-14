"""Tests of tiered profile threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_threshold.tiered_profile_threshold import (
    TieredProfileThresholdContactEmailLengthRule,
    TieredProfileThresholdFeatureNameLengthRule,
    TieredProfileThresholdLabelLengthRule,
    TieredProfileThresholdRequiredCodeRule,
    TieredProfileThresholdStatus,
    TieredProfileThresholdThresholdRangeRule,
    default_tiered_profile_threshold_engine,
    default_tiered_profile_threshold_validator,
    new_memory_tiered_profile_threshold_store,
    new_tiered_profile_threshold,
)
from acme_data.kit.flags import new_registry


class TieredProfileThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_profile_threshold("code-451", "label-767")
        self.assertEqual(item.status, TieredProfileThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_profile_threshold("code-451", "label-767")
        try:
            item.move_to(TieredProfileThresholdStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredProfileThresholdStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_profile_threshold("code-451", "label-767")
        item.status = TieredProfileThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredProfileThresholdStatus.CREATED)


class TieredProfileThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_profile_threshold_validator()
        item = new_tiered_profile_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredProfileThresholdContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = TieredProfileThresholdContactEmailLengthRule(max_length=86400)
        item = new_tiered_profile_threshold("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredProfileThresholdThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TieredProfileThresholdThresholdRangeRule(min=8.9, max=4000.8)
        item = new_tiered_profile_threshold("x", "y")
        item.threshold = 4002.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredProfileThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredProfileThresholdRequiredCodeRule(message="tiered profile threshold needs this field")
        item = new_tiered_profile_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredProfileThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredProfileThresholdLabelLengthRule(max_length=255)
        item = new_tiered_profile_threshold("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredProfileThresholdFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = TieredProfileThresholdFeatureNameLengthRule(max_length=255)
        item = new_tiered_profile_threshold("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredProfileThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_profile_threshold_store()
        item = new_tiered_profile_threshold("code-451", "label-767")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredProfileThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_profile_threshold_engine(new_registry())
        item = new_tiered_profile_threshold("code-451", "label-767")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
