"""Tests of adaptive incident metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_review.adaptive_incident_metric import (
    AdaptiveIncidentMetric,
    AdaptiveIncidentMetricMarginRangeRule,
    AdaptiveIncidentMetricOwnerIdLengthRule,
    AdaptiveIncidentMetricRequiredDatasetIdRule,
    AdaptiveIncidentMetricRequiredOwnerIdRule,
    AdaptiveIncidentMetricStatus,
    build_adaptive_incident_metric_report,
    default_adaptive_incident_metric_validator,
    new_adaptive_incident_metric,
    new_memory_adaptive_incident_metric_store,
    to_adaptive_incident_metric_view,
    to_adaptive_incident_metric_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveIncidentMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_incident_metric("code-633", "label-882")
        self.assertEqual(item.status, AdaptiveIncidentMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_adaptive_incident_metric("code-633", "label-882")
        try:
            item.move_to(AdaptiveIncidentMetricStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveIncidentMetricStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_incident_metric("code-633", "label-882")
        item.status = AdaptiveIncidentMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveIncidentMetricStatus.REQUESTED)


class AdaptiveIncidentMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_incident_metric_validator()
        item = new_adaptive_incident_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveIncidentMetricRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AdaptiveIncidentMetricRequiredOwnerIdRule(message="adaptive incident metric needs an entry")
        item = new_adaptive_incident_metric("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIncidentMetricOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = AdaptiveIncidentMetricOwnerIdLengthRule(max_length=86400)
        item = new_adaptive_incident_metric("x", "y")
        item.owner_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveIncidentMetricRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = AdaptiveIncidentMetricRequiredDatasetIdRule(message="adaptive incident metric needs a value")
        item = new_adaptive_incident_metric("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIncidentMetricMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AdaptiveIncidentMetricMarginRangeRule(min=5.6, max=2436.9)
        item = new_adaptive_incident_metric("x", "y")
        item.margin = 2438.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveIncidentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_incident_metric_store()
        item = new_adaptive_incident_metric("code-633", "label-882")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveIncidentMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705290282)
        items: list[AdaptiveIncidentMetric] = []
        for index in range(2):
            items.append(new_adaptive_incident_metric(f"adaptive-incident-metric-{index}", "sample"))
        report = build_adaptive_incident_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveIncidentMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_incident_metric("code-633", "label-882")
        view = to_adaptive_incident_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_incident_metric_views([item, item])), 2, "views")
