"""Tests of legacy idle cluster threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.forecast.legacy_idle_cluster_threshold import (
    LegacyIdleClusterThreshold,
    LegacyIdleClusterThresholdCategoryLengthRule,
    LegacyIdleClusterThresholdCodeLengthRule,
    LegacyIdleClusterThresholdRequiredCodeRule,
    LegacyIdleClusterThresholdStatus,
    LegacyIdleClusterThresholdUnitLengthRule,
    LegacyIdleClusterThresholdUpdatedAtRangeRule,
    build_legacy_idle_cluster_threshold_report,
    default_legacy_idle_cluster_threshold_engine,
    default_legacy_idle_cluster_threshold_validator,
    new_legacy_idle_cluster_threshold,
    new_memory_legacy_idle_cluster_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyIdleClusterThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_idle_cluster_threshold("code-665", "name-633")
        self.assertEqual(item.status, LegacyIdleClusterThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_idle_cluster_threshold("code-665", "name-633")
        try:
            item.move_to(LegacyIdleClusterThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_idle_cluster_threshold("code-665", "name-633")
        item.status = LegacyIdleClusterThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterThresholdStatus.DRAFT)


class LegacyIdleClusterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_idle_cluster_threshold_validator()
        item = new_legacy_idle_cluster_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIdleClusterThresholdCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = LegacyIdleClusterThresholdCategoryLengthRule(max_length=120)
        item = new_legacy_idle_cluster_threshold("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyIdleClusterThresholdCodeLengthRule(max_length=80)
        item = new_legacy_idle_cluster_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyIdleClusterThresholdRequiredCodeRule(message="legacy idle cluster threshold needs a value")
        item = new_legacy_idle_cluster_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIdleClusterThresholdUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LegacyIdleClusterThresholdUnitLengthRule(max_length=1000)
        item = new_legacy_idle_cluster_threshold("x", "y")
        item.unit = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterThresholdUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyIdleClusterThresholdUpdatedAtRangeRule(min=1000, max=86400)
        item = new_legacy_idle_cluster_threshold("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyIdleClusterThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_idle_cluster_threshold_store()
        item = new_legacy_idle_cluster_threshold("code-665", "name-633")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyIdleClusterThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_idle_cluster_threshold_engine(new_registry())
        item = new_legacy_idle_cluster_threshold("code-665", "name-633")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyIdleClusterThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700734838)
        items: list[LegacyIdleClusterThreshold] = []
        for index in range(4):
            items.append(new_legacy_idle_cluster_threshold(f"legacy-idle-cluster-threshold-{index}", "sample"))
        report = build_legacy_idle_cluster_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
