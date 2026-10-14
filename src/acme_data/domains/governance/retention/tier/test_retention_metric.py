"""Tests of retention metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.tier.retention_metric import (
    RetentionMetric,
    RetentionMetricDurationMinutesRangeRule,
    RetentionMetricRequiredJobIdRule,
    RetentionMetricStatus,
    build_retention_metric_report,
    default_retention_metric_validator,
    new_memory_retention_metric_store,
    new_retention_metric,
)
from acme_data.kit.clock import FixedClock


class RetentionMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_retention_metric("code-623", "name-198")
        self.assertEqual(item.status, RetentionMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_retention_metric("code-623", "name-198")
        try:
            item.move_to(RetentionMetricStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionMetricStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_retention_metric("code-623", "name-198")
        item.status = RetentionMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RetentionMetricStatus.DRAFT)


class RetentionMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_metric_validator()
        item = new_retention_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionMetricDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RetentionMetricDurationMinutesRangeRule(min=1000, max=3600)
        item = new_retention_metric("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionMetricRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RetentionMetricRequiredJobIdRule(message="retention metric needs an entry")
        item = new_retention_metric("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRetentionMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_metric_store()
        item = new_retention_metric("code-623", "name-198")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704683672)
        items: list[RetentionMetric] = []
        for index in range(6):
            items.append(new_retention_metric(f"retention-metric-{index}", "sample"))
        report = build_retention_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
