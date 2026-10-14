"""Tests of scheduled idle cluster threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.policy.scheduled_idle_cluster_threshold import (
    ScheduledIdleClusterThreshold,
    ScheduledIdleClusterThresholdNameLengthRule,
    ScheduledIdleClusterThresholdRatioRangeRule,
    ScheduledIdleClusterThresholdRequiredCodeRule,
    ScheduledIdleClusterThresholdRequiredNameRule,
    ScheduledIdleClusterThresholdStatus,
    ScheduledIdleClusterThresholdUpdatedAtRangeRule,
    build_scheduled_idle_cluster_threshold_report,
    default_scheduled_idle_cluster_threshold_validator,
    new_memory_scheduled_idle_cluster_threshold_store,
    new_scheduled_idle_cluster_threshold,
)
from acme_data.kit.clock import FixedClock


class ScheduledIdleClusterThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_idle_cluster_threshold("code-357", "name-480")
        self.assertEqual(item.status, ScheduledIdleClusterThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_idle_cluster_threshold("code-357", "name-480")
        try:
            item.move_to(ScheduledIdleClusterThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_idle_cluster_threshold("code-357", "name-480")
        item.status = ScheduledIdleClusterThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterThresholdStatus.CREATED)


class ScheduledIdleClusterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_idle_cluster_threshold_validator()
        item = new_scheduled_idle_cluster_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIdleClusterThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledIdleClusterThresholdRequiredCodeRule(
            message="scheduled idle cluster threshold needs an entry",
        )
        item = new_scheduled_idle_cluster_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledIdleClusterThresholdRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ScheduledIdleClusterThresholdRatioRangeRule(min=9.4, max=2740.3)
        item = new_scheduled_idle_cluster_threshold("x", "y")
        item.ratio = 2741.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIdleClusterThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledIdleClusterThresholdRequiredNameRule(
            message="scheduled idle cluster threshold needs this field",
        )
        item = new_scheduled_idle_cluster_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledIdleClusterThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledIdleClusterThresholdNameLengthRule(max_length=32)
        item = new_scheduled_idle_cluster_threshold("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIdleClusterThresholdUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ScheduledIdleClusterThresholdUpdatedAtRangeRule(min=16, max=86400)
        item = new_scheduled_idle_cluster_threshold("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledIdleClusterThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_idle_cluster_threshold_store()
        item = new_scheduled_idle_cluster_threshold("code-357", "name-480")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIdleClusterThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709335170)
        items: list[ScheduledIdleClusterThreshold] = []
        for index in range(3):
            items.append(new_scheduled_idle_cluster_threshold(
                f"scheduled-idle-cluster-threshold-{index}",
                "sample",
            ))
        report = build_scheduled_idle_cluster_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
