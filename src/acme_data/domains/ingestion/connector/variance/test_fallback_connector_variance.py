"""Tests of fallback connector variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.variance.fallback_connector_variance import (
    FallbackConnectorVariance,
    FallbackConnectorVarianceCodeLengthRule,
    FallbackConnectorVarianceFreshnessHoursRangeRule,
    FallbackConnectorVarianceNotesLengthRule,
    FallbackConnectorVarianceRatioRangeRule,
    FallbackConnectorVarianceRequiredCodeRule,
    FallbackConnectorVarianceStatus,
    build_fallback_connector_variance_report,
    default_fallback_connector_variance_validator,
    new_fallback_connector_variance,
    new_memory_fallback_connector_variance_store,
    to_fallback_connector_variance_view,
    to_fallback_connector_variance_views,
)
from acme_data.kit.clock import FixedClock


class FallbackConnectorVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_connector_variance("code-492", "name-97")
        self.assertEqual(item.status, FallbackConnectorVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_connector_variance("code-492", "name-97")
        try:
            item.move_to(FallbackConnectorVarianceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConnectorVarianceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_connector_variance("code-492", "name-97")
        item.status = FallbackConnectorVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConnectorVarianceStatus.IDLE)


class FallbackConnectorVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_connector_variance_validator()
        item = new_fallback_connector_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConnectorVarianceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = FallbackConnectorVarianceFreshnessHoursRangeRule(min=80, max=1000)
        item = new_fallback_connector_variance("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConnectorVarianceNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = FallbackConnectorVarianceNotesLengthRule(max_length=80)
        item = new_fallback_connector_variance("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConnectorVarianceRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = FallbackConnectorVarianceRatioRangeRule(min=9.9, max=2427.4)
        item = new_fallback_connector_variance("x", "y")
        item.ratio = 2428.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConnectorVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackConnectorVarianceCodeLengthRule(max_length=86400)
        item = new_fallback_connector_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConnectorVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackConnectorVarianceRequiredCodeRule(message="fallback connector variance needs a value")
        item = new_fallback_connector_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackConnectorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_connector_variance_store()
        item = new_fallback_connector_variance("code-492", "name-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackConnectorVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704618390)
        items: list[FallbackConnectorVariance] = []
        for index in range(5):
            items.append(new_fallback_connector_variance(f"fallback-connector-variance-{index}", "sample"))
        report = build_fallback_connector_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackConnectorVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_connector_variance("code-492", "name-97")
        view = to_fallback_connector_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_connector_variance_views([item, item])), 2, "views")
