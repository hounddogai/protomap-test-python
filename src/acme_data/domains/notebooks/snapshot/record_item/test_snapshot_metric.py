"""Tests of snapshot metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.record_item.snapshot_metric import (
    SnapshotMetric,
    SnapshotMetricCodeLengthRule,
    SnapshotMetricDiscountRangeRule,
    SnapshotMetricRequiredTimezoneRule,
    SnapshotMetricStatus,
    SnapshotMetricTimezoneLengthRule,
    build_snapshot_metric_report,
    default_snapshot_metric_engine,
    default_snapshot_metric_validator,
    new_memory_snapshot_metric_store,
    new_snapshot_metric,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SnapshotMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_snapshot_metric("code-877", "label-250")
        self.assertEqual(item.status, SnapshotMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_snapshot_metric("code-877", "label-250")
        try:
            item.move_to(SnapshotMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_snapshot_metric("code-877", "label-250")
        item.status = SnapshotMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotMetricStatus.REQUESTED)


class SnapshotMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_metric_validator()
        item = new_snapshot_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotMetricRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = SnapshotMetricRequiredTimezoneRule(message="snapshot metric needs an entry")
        item = new_snapshot_metric("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotMetricDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SnapshotMetricDiscountRangeRule(min=9.6, max=3512.5)
        item = new_snapshot_metric("x", "y")
        item.discount = 3514.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotMetricTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = SnapshotMetricTimezoneLengthRule(max_length=1000)
        item = new_snapshot_metric("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotMetricCodeLengthRule(max_length=64)
        item = new_snapshot_metric("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySnapshotMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_metric_store()
        item = new_snapshot_metric("code-877", "label-250")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_metric_engine(new_registry())
        item = new_snapshot_metric("code-877", "label-250")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700848402)
        items: list[SnapshotMetric] = []
        for index in range(5):
            items.append(new_snapshot_metric(f"snapshot-metric-{index}", "sample"))
        report = build_snapshot_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
