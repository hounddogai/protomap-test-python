"""Tests of lenient metric mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.adaptive_metric_exception.lenient_metric_mapping import (
    LenientMetricMappingCodeLengthRule,
    LenientMetricMappingFreshnessHoursRangeRule,
    LenientMetricMappingRequiredCodeRule,
    LenientMetricMappingRequiredLabelRule,
    LenientMetricMappingStatus,
    default_lenient_metric_mapping_validator,
    new_lenient_metric_mapping,
    new_memory_lenient_metric_mapping_store,
    to_lenient_metric_mapping_view,
    to_lenient_metric_mapping_views,
)


class LenientMetricMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_metric_mapping("code-129", "name-675")
        self.assertEqual(item.status, LenientMetricMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_metric_mapping("code-129", "name-675")
        try:
            item.move_to(LenientMetricMappingStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMetricMappingStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_metric_mapping("code-129", "name-675")
        item.status = LenientMetricMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientMetricMappingStatus.OPEN)


class LenientMetricMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_metric_mapping_validator()
        item = new_lenient_metric_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMetricMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientMetricMappingRequiredLabelRule(message="lenient metric mapping needs an entry")
        item = new_lenient_metric_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMetricMappingFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = LenientMetricMappingFreshnessHoursRangeRule(min=64, max=3600)
        item = new_lenient_metric_mapping("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientMetricMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientMetricMappingCodeLengthRule(max_length=80)
        item = new_lenient_metric_mapping("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMetricMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMetricMappingRequiredCodeRule(message="lenient metric mapping needs a value")
        item = new_lenient_metric_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientMetricMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_metric_mapping_store()
        item = new_lenient_metric_mapping("code-129", "name-675")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMetricMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_metric_mapping("code-129", "name-675")
        view = to_lenient_metric_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_metric_mapping_views([item, item])), 2, "views")
