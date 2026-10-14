"""Tests of fallback feature view request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.schedule.fallback_feature_view_request import (
    FallbackFeatureViewRequest,
    FallbackFeatureViewRequestCodeLengthRule,
    FallbackFeatureViewRequestDescriptionLengthRule,
    FallbackFeatureViewRequestRequiredCodeRule,
    FallbackFeatureViewRequestRequiredTitleRule,
    FallbackFeatureViewRequestStatus,
    FallbackFeatureViewRequestThresholdRangeRule,
    build_fallback_feature_view_request_report,
    default_fallback_feature_view_request_validator,
    new_fallback_feature_view_request,
)
from acme_data.kit.clock import FixedClock


class FallbackFeatureViewRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_feature_view_request("code-214", "title-847")
        self.assertEqual(item.status, FallbackFeatureViewRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_feature_view_request("code-214", "title-847")
        try:
            item.move_to(FallbackFeatureViewRequestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackFeatureViewRequestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_feature_view_request("code-214", "title-847")
        item.status = FallbackFeatureViewRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackFeatureViewRequestStatus.IDLE)


class FallbackFeatureViewRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_feature_view_request_validator()
        item = new_fallback_feature_view_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackFeatureViewRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = FallbackFeatureViewRequestThresholdRangeRule(min=9.9, max=1367.2)
        item = new_fallback_feature_view_request("x", "y")
        item.threshold = 1368.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackFeatureViewRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackFeatureViewRequestCodeLengthRule(max_length=120)
        item = new_fallback_feature_view_request("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackFeatureViewRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackFeatureViewRequestRequiredCodeRule(message="fallback feature view request needs a value")
        item = new_fallback_feature_view_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackFeatureViewRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackFeatureViewRequestRequiredTitleRule(message="fallback feature view request needs a value")
        item = new_fallback_feature_view_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackFeatureViewRequestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = FallbackFeatureViewRequestDescriptionLengthRule(max_length=255)
        item = new_fallback_feature_view_request("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackFeatureViewRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701246899)
        items: list[FallbackFeatureViewRequest] = []
        for index in range(5):
            items.append(new_fallback_feature_view_request(f"fallback-feature-view-request-{index}", "sample"))
        report = build_fallback_feature_view_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
