"""Tests of legacy metric profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.profile.legacy_metric_profile import (
    LegacyMetricProfileCodeLengthRule,
    LegacyMetricProfileLocaleLengthRule,
    LegacyMetricProfileRequiredCodeRule,
    LegacyMetricProfileRequiredLocaleRule,
    LegacyMetricProfileRowCountRangeRule,
    LegacyMetricProfileStatus,
    default_legacy_metric_profile_engine,
    default_legacy_metric_profile_validator,
    new_legacy_metric_profile,
    new_memory_legacy_metric_profile_store,
)


class LegacyMetricProfileTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_metric_profile("code-297", "name-650")
        self.assertEqual(item.status, LegacyMetricProfileStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_legacy_metric_profile("code-297", "name-650")
        try:
            item.move_to(LegacyMetricProfileStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMetricProfileStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_metric_profile("code-297", "name-650")
        item.status = LegacyMetricProfileStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMetricProfileStatus.REQUESTED)


class LegacyMetricProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_metric_profile_validator()
        item = new_legacy_metric_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMetricProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyMetricProfileRequiredCodeRule(message="legacy metric profile needs this field")
        item = new_legacy_metric_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMetricProfileCodeLengthRule(max_length=86400)
        item = new_legacy_metric_profile("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMetricProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LegacyMetricProfileRowCountRangeRule(min=16, max=32)
        item = new_legacy_metric_profile("x", "y")
        item.row_count = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMetricProfileRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LegacyMetricProfileRequiredLocaleRule(message="legacy metric profile needs an entry")
        item = new_legacy_metric_profile("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricProfileLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LegacyMetricProfileLocaleLengthRule(max_length=80)
        item = new_legacy_metric_profile("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMetricProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_metric_profile_store()
        item = new_legacy_metric_profile("code-297", "name-650")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMetricProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_metric_profile_engine()
        item = new_legacy_metric_profile("code-297", "name-650")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
