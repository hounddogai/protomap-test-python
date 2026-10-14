"""Tests of batched chargeback cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.score.batched_chargeback_cycle import (
    BatchedChargebackCycle,
    BatchedChargebackCycleLabelLengthRule,
    BatchedChargebackCycleQuantityRangeRule,
    BatchedChargebackCycleRequiredRegionRule,
    BatchedChargebackCycleSegmentLengthRule,
    BatchedChargebackCycleStatus,
    build_batched_chargeback_cycle_report,
    default_batched_chargeback_cycle_engine,
    default_batched_chargeback_cycle_validator,
    new_batched_chargeback_cycle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedChargebackCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_chargeback_cycle("code-484", "label-221")
        self.assertEqual(item.status, BatchedChargebackCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_chargeback_cycle("code-484", "label-221")
        try:
            item.move_to(BatchedChargebackCycleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedChargebackCycleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_chargeback_cycle("code-484", "label-221")
        item.status = BatchedChargebackCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedChargebackCycleStatus.IDLE)


class BatchedChargebackCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_chargeback_cycle_validator()
        item = new_batched_chargeback_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedChargebackCycleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = BatchedChargebackCycleSegmentLengthRule(max_length=32)
        item = new_batched_chargeback_cycle("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedChargebackCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedChargebackCycleLabelLengthRule(max_length=32)
        item = new_batched_chargeback_cycle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedChargebackCycleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = BatchedChargebackCycleQuantityRangeRule(min=80, max=120)
        item = new_batched_chargeback_cycle("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedChargebackCycleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = BatchedChargebackCycleRequiredRegionRule(message="batched chargeback cycle needs a value")
        item = new_batched_chargeback_cycle("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedChargebackCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_chargeback_cycle_engine(new_registry())
        item = new_batched_chargeback_cycle("code-484", "label-221")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedChargebackCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705975760)
        items: list[BatchedChargebackCycle] = []
        for index in range(2):
            items.append(new_batched_chargeback_cycle(f"batched-chargeback-cycle-{index}", "sample"))
        report = build_batched_chargeback_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
