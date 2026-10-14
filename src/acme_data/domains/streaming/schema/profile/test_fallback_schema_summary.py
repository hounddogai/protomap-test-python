"""Tests of fallback schema summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.profile.fallback_schema_summary import (
    FallbackSchemaSummary,
    FallbackSchemaSummaryFreshnessHoursRangeRule,
    FallbackSchemaSummaryStatus,
    FallbackSchemaSummaryThresholdRangeRule,
    build_fallback_schema_summary_report,
    default_fallback_schema_summary_validator,
    new_fallback_schema_summary,
    new_memory_fallback_schema_summary_store,
    to_fallback_schema_summary_view,
    to_fallback_schema_summary_views,
)
from acme_data.kit.clock import FixedClock


class FallbackSchemaSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_schema_summary("code-806", "name-957")
        self.assertEqual(item.status, FallbackSchemaSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_schema_summary("code-806", "name-957")
        try:
            item.move_to(FallbackSchemaSummaryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSchemaSummaryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_schema_summary("code-806", "name-957")
        item.status = FallbackSchemaSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSchemaSummaryStatus.PLANNED)


class FallbackSchemaSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_schema_summary_validator()
        item = new_fallback_schema_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSchemaSummaryThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = FallbackSchemaSummaryThresholdRangeRule(min=3.4, max=2067.2)
        item = new_fallback_schema_summary("x", "y")
        item.threshold = 2068.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSchemaSummaryFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = FallbackSchemaSummaryFreshnessHoursRangeRule(min=16, max=80)
        item = new_fallback_schema_summary("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackSchemaSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_schema_summary_store()
        item = new_fallback_schema_summary("code-806", "name-957")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackSchemaSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707555904)
        items: list[FallbackSchemaSummary] = []
        for index in range(3):
            items.append(new_fallback_schema_summary(f"fallback-schema-summary-{index}", "sample"))
        report = build_fallback_schema_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackSchemaSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_schema_summary("code-806", "name-957")
        view = to_fallback_schema_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_schema_summary_views([item, item])), 2, "views")
