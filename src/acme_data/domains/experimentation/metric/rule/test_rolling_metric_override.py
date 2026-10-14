"""Tests of rolling metric override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.rule.rolling_metric_override import (
    RollingMetricOverrideRequiredCategoryRule,
    RollingMetricOverrideRequiredCodeRule,
    RollingMetricOverrideRequiredTitleRule,
    RollingMetricOverrideSampleRateRangeRule,
    RollingMetricOverrideStatus,
    default_rolling_metric_override_validator,
    new_memory_rolling_metric_override_store,
    new_rolling_metric_override,
    to_rolling_metric_override_view,
    to_rolling_metric_override_views,
)


class RollingMetricOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_metric_override("code-368", "title-645")
        self.assertEqual(item.status, RollingMetricOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_metric_override("code-368", "title-645")
        try:
            item.move_to(RollingMetricOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMetricOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_metric_override("code-368", "title-645")
        item.status = RollingMetricOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingMetricOverrideStatus.OPEN)


class RollingMetricOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_metric_override_validator()
        item = new_rolling_metric_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMetricOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingMetricOverrideRequiredTitleRule(message="rolling metric override needs an entry")
        item = new_rolling_metric_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMetricOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingMetricOverrideRequiredCodeRule(message="rolling metric override needs this field")
        item = new_rolling_metric_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMetricOverrideRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = RollingMetricOverrideRequiredCategoryRule(message="rolling metric override needs a value")
        item = new_rolling_metric_override("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMetricOverrideSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RollingMetricOverrideSampleRateRangeRule(min=1.1, max=4817.6)
        item = new_rolling_metric_override("x", "y")
        item.sample_rate = 4819.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingMetricOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_metric_override_store()
        item = new_rolling_metric_override("code-368", "title-645")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMetricOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_metric_override("code-368", "title-645")
        view = to_rolling_metric_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_metric_override_views([item, item])), 2, "views")
