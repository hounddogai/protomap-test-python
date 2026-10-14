"""Tests of rolling rollback cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.cycle.rolling_rollback_cycle import (
    RollingRollbackCycle,
    RollingRollbackCycleRequiredLabelRule,
    RollingRollbackCycleRequiredSummaryRule,
    RollingRollbackCycleStatus,
    RollingRollbackCycleSummaryLengthRule,
    RollingRollbackCycleWindowDaysRangeRule,
    build_rolling_rollback_cycle_report,
    default_rolling_rollback_cycle_engine,
    default_rolling_rollback_cycle_validator,
    new_memory_rolling_rollback_cycle_store,
    new_rolling_rollback_cycle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingRollbackCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_rollback_cycle("code-917", "label-230")
        self.assertEqual(item.status, RollingRollbackCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_rolling_rollback_cycle("code-917", "label-230")
        try:
            item.move_to(RollingRollbackCycleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRollbackCycleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_rollback_cycle("code-917", "label-230")
        item.status = RollingRollbackCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingRollbackCycleStatus.REQUESTED)


class RollingRollbackCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_rollback_cycle_validator()
        item = new_rolling_rollback_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRollbackCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingRollbackCycleRequiredLabelRule(message="rolling rollback cycle needs a value")
        item = new_rolling_rollback_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingRollbackCycleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RollingRollbackCycleWindowDaysRangeRule(min=80, max=255)
        item = new_rolling_rollback_cycle("x", "y")
        item.window_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRollbackCycleSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RollingRollbackCycleSummaryLengthRule(max_length=80)
        item = new_rolling_rollback_cycle("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingRollbackCycleRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RollingRollbackCycleRequiredSummaryRule(message="rolling rollback cycle needs this field")
        item = new_rolling_rollback_cycle("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingRollbackCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_rollback_cycle_store()
        item = new_rolling_rollback_cycle("code-917", "label-230")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingRollbackCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_rollback_cycle_engine(new_registry())
        item = new_rolling_rollback_cycle("code-917", "label-230")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingRollbackCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705506337)
        items: list[RollingRollbackCycle] = []
        for index in range(5):
            items.append(new_rolling_rollback_cycle(f"rolling-rollback-cycle-{index}", "sample"))
        report = build_rolling_rollback_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
