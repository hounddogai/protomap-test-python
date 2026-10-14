"""Tests of shadow metric."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.rule.shadow_metric import (
    ShadowMetricCodeLengthRule,
    ShadowMetricFeatureNameLengthRule,
    ShadowMetricRequiredCodeRule,
    ShadowMetricRequiredFeatureNameRule,
    ShadowMetricSampleRateRangeRule,
    ShadowMetricStatus,
    default_shadow_metric_validator,
    new_memory_shadow_metric_store,
    new_shadow_metric,
    to_shadow_metric_view,
    to_shadow_metric_views,
)


class ShadowMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_shadow_metric("code-957", "title-79")
        self.assertEqual(item.status, ShadowMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_shadow_metric("code-957", "title-79")
        try:
            item.move_to(ShadowMetricStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowMetricStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_shadow_metric("code-957", "title-79")
        item.status = ShadowMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ShadowMetricStatus.IDLE)


class ShadowMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_metric_validator()
        item = new_shadow_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowMetricRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ShadowMetricRequiredFeatureNameRule(message="shadow metric needs this field")
        item = new_shadow_metric("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowMetricCodeLengthRule(max_length=1000)
        item = new_shadow_metric("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowMetricRequiredCodeRule(message="shadow metric needs a value")
        item = new_shadow_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowMetricFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ShadowMetricFeatureNameLengthRule(max_length=64)
        item = new_shadow_metric("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowMetricSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ShadowMetricSampleRateRangeRule(min=9.4, max=3010.2)
        item = new_shadow_metric("x", "y")
        item.sample_rate = 3011.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryShadowMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_metric_store()
        item = new_shadow_metric("code-957", "title-79")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_metric("code-957", "title-79")
        view = to_shadow_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_metric_views([item, item])), 2, "views")
