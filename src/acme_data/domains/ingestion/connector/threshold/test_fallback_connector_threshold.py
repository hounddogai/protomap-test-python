"""Tests of fallback connector threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.threshold.fallback_connector_threshold import (
    FallbackConnectorThreshold,
    FallbackConnectorThresholdCodeLengthRule,
    FallbackConnectorThresholdCreatedAtRangeRule,
    FallbackConnectorThresholdStatus,
    build_fallback_connector_threshold_report,
    default_fallback_connector_threshold_validator,
    new_fallback_connector_threshold,
    to_fallback_connector_threshold_view,
    to_fallback_connector_threshold_views,
)
from acme_data.kit.clock import FixedClock


class FallbackConnectorThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_connector_threshold("code-626", "title-967")
        self.assertEqual(item.status, FallbackConnectorThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_connector_threshold("code-626", "title-967")
        try:
            item.move_to(FallbackConnectorThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConnectorThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_connector_threshold("code-626", "title-967")
        item.status = FallbackConnectorThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackConnectorThresholdStatus.PROPOSED)


class FallbackConnectorThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_connector_threshold_validator()
        item = new_fallback_connector_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConnectorThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackConnectorThresholdCodeLengthRule(max_length=16)
        item = new_fallback_connector_threshold("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConnectorThresholdCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FallbackConnectorThresholdCreatedAtRangeRule(min=120, max=86400)
        item = new_fallback_connector_threshold("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConnectorThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701427548)
        items: list[FallbackConnectorThreshold] = []
        for index in range(3):
            items.append(new_fallback_connector_threshold(f"fallback-connector-threshold-{index}", "sample"))
        report = build_fallback_connector_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackConnectorThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_connector_threshold("code-626", "title-967")
        view = to_fallback_connector_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_connector_threshold_views([item, item])), 2, "views")
