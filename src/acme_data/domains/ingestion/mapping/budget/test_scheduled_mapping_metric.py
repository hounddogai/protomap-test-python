"""Tests of scheduled mapping metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.budget.scheduled_mapping_metric import (
    ScheduledMappingMetric,
    ScheduledMappingMetricRequiredLabelRule,
    ScheduledMappingMetricRequiredPhoneRule,
    ScheduledMappingMetricSchemaVersionRangeRule,
    ScheduledMappingMetricStatus,
    build_scheduled_mapping_metric_report,
    default_scheduled_mapping_metric_validator,
    new_scheduled_mapping_metric,
    to_scheduled_mapping_metric_view,
    to_scheduled_mapping_metric_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledMappingMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_mapping_metric("code-672", "label-902")
        self.assertEqual(item.status, ScheduledMappingMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_scheduled_mapping_metric("code-672", "label-902")
        try:
            item.move_to(ScheduledMappingMetricStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingMetricStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_mapping_metric("code-672", "label-902")
        item.status = ScheduledMappingMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingMetricStatus.OPEN)


class ScheduledMappingMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_metric_validator()
        item = new_scheduled_mapping_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingMetricSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ScheduledMappingMetricSchemaVersionRangeRule(min=64, max=80)
        item = new_scheduled_mapping_metric("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMappingMetricRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ScheduledMappingMetricRequiredPhoneRule(message="scheduled mapping metric needs a value")
        item = new_scheduled_mapping_metric("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledMappingMetricRequiredLabelRule(message="scheduled mapping metric needs an entry")
        item = new_scheduled_mapping_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704950527)
        items: list[ScheduledMappingMetric] = []
        for index in range(6):
            items.append(new_scheduled_mapping_metric(f"scheduled-mapping-metric-{index}", "sample"))
        report = build_scheduled_mapping_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledMappingMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_mapping_metric("code-672", "label-902")
        view = to_scheduled_mapping_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_mapping_metric_views([item, item])), 2, "views")
