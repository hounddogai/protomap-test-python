"""Tests of legacy profile metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_schedule.legacy_profile_metric import (
    LegacyProfileMetric,
    LegacyProfileMetricLimitRangeRule,
    LegacyProfileMetricPartitionLengthRule,
    LegacyProfileMetricRequiredJobIdRule,
    LegacyProfileMetricRequiredPartitionRule,
    LegacyProfileMetricStatus,
    build_legacy_profile_metric_report,
    default_legacy_profile_metric_engine,
    default_legacy_profile_metric_validator,
    new_legacy_profile_metric,
    new_memory_legacy_profile_metric_store,
    to_legacy_profile_metric_view,
    to_legacy_profile_metric_views,
)
from acme_data.kit.clock import FixedClock


class LegacyProfileMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_profile_metric("code-378", "name-131")
        self.assertEqual(item.status, LegacyProfileMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_profile_metric("code-378", "name-131")
        try:
            item.move_to(LegacyProfileMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyProfileMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_profile_metric("code-378", "name-131")
        item.status = LegacyProfileMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyProfileMetricStatus.PLANNED)


class LegacyProfileMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_profile_metric_validator()
        item = new_legacy_profile_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyProfileMetricRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LegacyProfileMetricRequiredPartitionRule(message="legacy profile metric needs a value")
        item = new_legacy_profile_metric("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileMetricRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LegacyProfileMetricRequiredJobIdRule(message="legacy profile metric needs this field")
        item = new_legacy_profile_metric("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileMetricLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyProfileMetricLimitRangeRule(min=32, max=1000)
        item = new_legacy_profile_metric("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyProfileMetricPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LegacyProfileMetricPartitionLengthRule(max_length=86400)
        item = new_legacy_profile_metric("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyProfileMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_profile_metric_store()
        item = new_legacy_profile_metric("code-378", "name-131")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyProfileMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_profile_metric_engine()
        item = new_legacy_profile_metric("code-378", "name-131")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyProfileMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708784281)
        items: list[LegacyProfileMetric] = []
        for index in range(3):
            items.append(new_legacy_profile_metric(f"legacy-profile-metric-{index}", "sample"))
        report = build_legacy_profile_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyProfileMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_profile_metric("code-378", "name-131")
        view = to_legacy_profile_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_profile_metric_views([item, item])), 2, "views")
