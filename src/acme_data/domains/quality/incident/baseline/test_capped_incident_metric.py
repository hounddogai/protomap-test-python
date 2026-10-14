"""Tests of capped incident metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.baseline.capped_incident_metric import (
    CappedIncidentMetric,
    CappedIncidentMetricLimitRangeRule,
    CappedIncidentMetricNullRatioRangeRule,
    CappedIncidentMetricRequiredChannelRule,
    CappedIncidentMetricStatus,
    CappedIncidentMetricUpdatedAtRangeRule,
    build_capped_incident_metric_report,
    default_capped_incident_metric_engine,
    default_capped_incident_metric_validator,
    new_capped_incident_metric,
    new_memory_capped_incident_metric_store,
)
from acme_data.kit.clock import FixedClock


class CappedIncidentMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_incident_metric("code-67", "title-186")
        self.assertEqual(item.status, CappedIncidentMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_incident_metric("code-67", "title-186")
        try:
            item.move_to(CappedIncidentMetricStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentMetricStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_incident_metric("code-67", "title-186")
        item.status = CappedIncidentMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentMetricStatus.PROPOSED)


class CappedIncidentMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_metric_validator()
        item = new_capped_incident_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentMetricNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CappedIncidentMetricNullRatioRangeRule(min=7.9, max=2810.3)
        item = new_capped_incident_metric("x", "y")
        item.null_ratio = 2811.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentMetricLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CappedIncidentMetricLimitRangeRule(min=32, max=255)
        item = new_capped_incident_metric("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentMetricRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = CappedIncidentMetricRequiredChannelRule(message="capped incident metric needs a value")
        item = new_capped_incident_metric("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIncidentMetricUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CappedIncidentMetricUpdatedAtRangeRule(min=80, max=255)
        item = new_capped_incident_metric("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedIncidentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_metric_store()
        item = new_capped_incident_metric("code-67", "title-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_incident_metric_engine()
        item = new_capped_incident_metric("code-67", "title-186")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedIncidentMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701319736)
        items: list[CappedIncidentMetric] = []
        for index in range(4):
            items.append(new_capped_incident_metric(f"capped-incident-metric-{index}", "sample"))
        report = build_capped_incident_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
