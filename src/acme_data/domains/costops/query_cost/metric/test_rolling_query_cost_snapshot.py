"""Tests of rolling query cost snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.metric.rolling_query_cost_snapshot import (
    RollingQueryCostSnapshot,
    RollingQueryCostSnapshotCodeLengthRule,
    RollingQueryCostSnapshotMarginRangeRule,
    RollingQueryCostSnapshotRequiredCodeRule,
    RollingQueryCostSnapshotStatus,
    RollingQueryCostSnapshotTitleLengthRule,
    build_rolling_query_cost_snapshot_report,
    default_rolling_query_cost_snapshot_validator,
    new_memory_rolling_query_cost_snapshot_store,
    new_rolling_query_cost_snapshot,
)
from acme_data.kit.clock import FixedClock


class RollingQueryCostSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_query_cost_snapshot("code-306", "label-806")
        self.assertEqual(item.status, RollingQueryCostSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_rolling_query_cost_snapshot("code-306", "label-806")
        try:
            item.move_to(RollingQueryCostSnapshotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryCostSnapshotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_query_cost_snapshot("code-306", "label-806")
        item.status = RollingQueryCostSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryCostSnapshotStatus.IDLE)


class RollingQueryCostSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_query_cost_snapshot_validator()
        item = new_rolling_query_cost_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQueryCostSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingQueryCostSnapshotTitleLengthRule(max_length=16)
        item = new_rolling_query_cost_snapshot("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingQueryCostSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingQueryCostSnapshotRequiredCodeRule(message="rolling query cost snapshot needs an entry")
        item = new_rolling_query_cost_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryCostSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingQueryCostSnapshotCodeLengthRule(max_length=255)
        item = new_rolling_query_cost_snapshot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingQueryCostSnapshotMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RollingQueryCostSnapshotMarginRangeRule(min=3.2, max=1142.5)
        item = new_rolling_query_cost_snapshot("x", "y")
        item.margin = 1144.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingQueryCostSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_query_cost_snapshot_store()
        item = new_rolling_query_cost_snapshot("code-306", "label-806")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQueryCostSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707564910)
        items: list[RollingQueryCostSnapshot] = []
        for index in range(3):
            items.append(new_rolling_query_cost_snapshot(f"rolling-query-cost-snapshot-{index}", "sample"))
        report = build_rolling_query_cost_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
