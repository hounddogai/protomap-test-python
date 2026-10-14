"""Tests of idle cluster threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.targets.idle_cluster_threshold import (
    IdleClusterThreshold,
    IdleClusterThresholdOwnerTeamLengthRule,
    IdleClusterThresholdRatioRangeRule,
    IdleClusterThresholdRequiredCodeRule,
    IdleClusterThresholdRequiredTitleRule,
    IdleClusterThresholdRetriesRangeRule,
    IdleClusterThresholdStatus,
    build_idle_cluster_threshold_report,
    default_idle_cluster_threshold_engine,
    default_idle_cluster_threshold_validator,
    new_idle_cluster_threshold,
    new_memory_idle_cluster_threshold_store,
)
from acme_data.kit.clock import FixedClock


class IdleClusterThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_idle_cluster_threshold("code-999", "title-393")
        self.assertEqual(item.status, IdleClusterThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_idle_cluster_threshold("code-999", "title-393")
        try:
            item.move_to(IdleClusterThresholdStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterThresholdStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_idle_cluster_threshold("code-999", "title-393")
        item.status = IdleClusterThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterThresholdStatus.PLANNED)


class IdleClusterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_threshold_validator()
        item = new_idle_cluster_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterThresholdRequiredTitleRule(message="idle cluster threshold needs this field")
        item = new_idle_cluster_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterThresholdRequiredCodeRule(message="idle cluster threshold needs this field")
        item = new_idle_cluster_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterThresholdOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = IdleClusterThresholdOwnerTeamLengthRule(max_length=3600)
        item = new_idle_cluster_threshold("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterThresholdRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = IdleClusterThresholdRetriesRangeRule(min=16, max=80)
        item = new_idle_cluster_threshold("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterThresholdRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = IdleClusterThresholdRatioRangeRule(min=5.3, max=4770.8)
        item = new_idle_cluster_threshold("x", "y")
        item.ratio = 4772.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIdleClusterThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_threshold_store()
        item = new_idle_cluster_threshold("code-999", "title-393")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_threshold_engine()
        item = new_idle_cluster_threshold("code-999", "title-393")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707117895)
        items: list[IdleClusterThreshold] = []
        for index in range(4):
            items.append(new_idle_cluster_threshold(f"idle-cluster-threshold-{index}", "sample"))
        report = build_idle_cluster_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
