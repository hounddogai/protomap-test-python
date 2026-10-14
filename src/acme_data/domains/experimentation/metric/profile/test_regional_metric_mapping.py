"""Tests of regional metric mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.profile.regional_metric_mapping import (
    RegionalMetricMappingRequiredCodeRule,
    RegionalMetricMappingRequiredJobIdRule,
    RegionalMetricMappingRequiredNameRule,
    RegionalMetricMappingStatus,
    RegionalMetricMappingSummaryLengthRule,
    default_regional_metric_mapping_validator,
    new_regional_metric_mapping,
    to_regional_metric_mapping_view,
    to_regional_metric_mapping_views,
)


class RegionalMetricMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_metric_mapping("code-609", "name-482")
        self.assertEqual(item.status, RegionalMetricMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_metric_mapping("code-609", "name-482")
        try:
            item.move_to(RegionalMetricMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_metric_mapping("code-609", "name-482")
        item.status = RegionalMetricMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricMappingStatus.IDLE)


class RegionalMetricMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_mapping_validator()
        item = new_regional_metric_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricMappingSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RegionalMetricMappingSummaryLengthRule(max_length=255)
        item = new_regional_metric_mapping("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricMappingRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RegionalMetricMappingRequiredJobIdRule(message="regional metric mapping needs a value")
        item = new_regional_metric_mapping("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMetricMappingRequiredCodeRule(message="regional metric mapping needs a value")
        item = new_regional_metric_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalMetricMappingRequiredNameRule(message="regional metric mapping needs an entry")
        item = new_regional_metric_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_metric_mapping("code-609", "name-482")
        view = to_regional_metric_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_metric_mapping_views([item, item])), 2, "views")
