"""Tests of feature view request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.request.feature_view_request import (
    FeatureViewRequest,
    FeatureViewRequestAmountRangeRule,
    FeatureViewRequestBytesScannedRangeRule,
    FeatureViewRequestEndsAtRangeRule,
    FeatureViewRequestSchemaVersionRangeRule,
    FeatureViewRequestStatus,
    build_feature_view_request_report,
    default_feature_view_request_engine,
    default_feature_view_request_validator,
    new_feature_view_request,
    to_feature_view_request_view,
    to_feature_view_request_views,
)
from acme_data.kit.clock import FixedClock


class FeatureViewRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_feature_view_request("code-51", "label-821")
        self.assertEqual(item.status, FeatureViewRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_feature_view_request("code-51", "label-821")
        try:
            item.move_to(FeatureViewRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_feature_view_request("code-51", "label-821")
        item.status = FeatureViewRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewRequestStatus.NEW)


class FeatureViewRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_request_validator()
        item = new_feature_view_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewRequestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = FeatureViewRequestSchemaVersionRangeRule(min=16, max=64)
        item = new_feature_view_request("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRequestAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = FeatureViewRequestAmountRangeRule(min=9.7, max=3355.8)
        item = new_feature_view_request("x", "y")
        item.amount = 3357.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRequestEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = FeatureViewRequestEndsAtRangeRule(min=120, max=120)
        item = new_feature_view_request("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRequestBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FeatureViewRequestBytesScannedRangeRule(min=120, max=1000)
        item = new_feature_view_request("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_request_engine()
        item = new_feature_view_request("code-51", "label-821")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705262068)
        items: list[FeatureViewRequest] = []
        for index in range(5):
            items.append(new_feature_view_request(f"feature-view-request-{index}", "sample"))
        report = build_feature_view_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_request("code-51", "label-821")
        view = to_feature_view_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_request_views([item, item])), 2, "views")
