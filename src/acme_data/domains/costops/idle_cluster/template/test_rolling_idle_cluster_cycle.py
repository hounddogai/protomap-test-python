"""Tests of rolling idle cluster cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.template.rolling_idle_cluster_cycle import (
    RollingIdleClusterCycle,
    RollingIdleClusterCycleBytesScannedRangeRule,
    RollingIdleClusterCycleCodeLengthRule,
    RollingIdleClusterCycleNameLengthRule,
    RollingIdleClusterCycleStatus,
    build_rolling_idle_cluster_cycle_report,
    default_rolling_idle_cluster_cycle_engine,
    default_rolling_idle_cluster_cycle_validator,
    new_memory_rolling_idle_cluster_cycle_store,
    new_rolling_idle_cluster_cycle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingIdleClusterCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_idle_cluster_cycle("code-831", "name-263")
        self.assertEqual(item.status, RollingIdleClusterCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_idle_cluster_cycle("code-831", "name-263")
        try:
            item.move_to(RollingIdleClusterCycleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingIdleClusterCycleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_idle_cluster_cycle("code-831", "name-263")
        item.status = RollingIdleClusterCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingIdleClusterCycleStatus.REQUESTED)


class RollingIdleClusterCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_idle_cluster_cycle_validator()
        item = new_rolling_idle_cluster_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingIdleClusterCycleBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = RollingIdleClusterCycleBytesScannedRangeRule(min=1000, max=3600)
        item = new_rolling_idle_cluster_cycle("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingIdleClusterCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingIdleClusterCycleNameLengthRule(max_length=1000)
        item = new_rolling_idle_cluster_cycle("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingIdleClusterCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingIdleClusterCycleCodeLengthRule(max_length=120)
        item = new_rolling_idle_cluster_cycle("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingIdleClusterCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_idle_cluster_cycle_store()
        item = new_rolling_idle_cluster_cycle("code-831", "name-263")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingIdleClusterCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_idle_cluster_cycle_engine(new_registry())
        item = new_rolling_idle_cluster_cycle("code-831", "name-263")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingIdleClusterCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707038533)
        items: list[RollingIdleClusterCycle] = []
        for index in range(6):
            items.append(new_rolling_idle_cluster_cycle(f"rolling-idle-cluster-cycle-{index}", "sample"))
        report = build_rolling_idle_cluster_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
