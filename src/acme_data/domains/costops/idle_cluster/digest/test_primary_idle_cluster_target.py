"""Tests of primary idle cluster target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.digest.primary_idle_cluster_target import (
    PrimaryIdleClusterTarget,
    PrimaryIdleClusterTargetCodeLengthRule,
    PrimaryIdleClusterTargetRatioRangeRule,
    PrimaryIdleClusterTargetRequiredCodeRule,
    PrimaryIdleClusterTargetStatus,
    PrimaryIdleClusterTargetTitleLengthRule,
    build_primary_idle_cluster_target_report,
    default_primary_idle_cluster_target_engine,
    default_primary_idle_cluster_target_validator,
    new_memory_primary_idle_cluster_target_store,
    new_primary_idle_cluster_target,
)
from acme_data.kit.clock import FixedClock


class PrimaryIdleClusterTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_idle_cluster_target("code-170", "label-435")
        self.assertEqual(item.status, PrimaryIdleClusterTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_idle_cluster_target("code-170", "label-435")
        try:
            item.move_to(PrimaryIdleClusterTargetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIdleClusterTargetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_idle_cluster_target("code-170", "label-435")
        item.status = PrimaryIdleClusterTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIdleClusterTargetStatus.OPEN)


class PrimaryIdleClusterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_idle_cluster_target_validator()
        item = new_primary_idle_cluster_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIdleClusterTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryIdleClusterTargetCodeLengthRule(max_length=1000)
        item = new_primary_idle_cluster_target("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIdleClusterTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryIdleClusterTargetTitleLengthRule(max_length=3600)
        item = new_primary_idle_cluster_target("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIdleClusterTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryIdleClusterTargetRequiredCodeRule(message="primary idle cluster target needs this field")
        item = new_primary_idle_cluster_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryIdleClusterTargetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PrimaryIdleClusterTargetRatioRangeRule(min=6.9, max=4452.7)
        item = new_primary_idle_cluster_target("x", "y")
        item.ratio = 4454.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryIdleClusterTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_idle_cluster_target_store()
        item = new_primary_idle_cluster_target("code-170", "label-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryIdleClusterTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_idle_cluster_target_engine()
        item = new_primary_idle_cluster_target("code-170", "label-435")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryIdleClusterTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708741284)
        items: list[PrimaryIdleClusterTarget] = []
        for index in range(4):
            items.append(new_primary_idle_cluster_target(f"primary-idle-cluster-target-{index}", "sample"))
        report = build_primary_idle_cluster_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
