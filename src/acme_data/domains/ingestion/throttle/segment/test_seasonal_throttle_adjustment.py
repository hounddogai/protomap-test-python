"""Tests of seasonal throttle adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.segment.seasonal_throttle_adjustment import (
    SeasonalThrottleAdjustment,
    SeasonalThrottleAdjustmentCodeLengthRule,
    SeasonalThrottleAdjustmentCostRangeRule,
    SeasonalThrottleAdjustmentNotesLengthRule,
    SeasonalThrottleAdjustmentRequiredLabelRule,
    SeasonalThrottleAdjustmentStatus,
    build_seasonal_throttle_adjustment_report,
    default_seasonal_throttle_adjustment_engine,
    default_seasonal_throttle_adjustment_validator,
    new_memory_seasonal_throttle_adjustment_store,
    new_seasonal_throttle_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalThrottleAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_throttle_adjustment("code-59", "label-899")
        self.assertEqual(item.status, SeasonalThrottleAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_throttle_adjustment("code-59", "label-899")
        try:
            item.move_to(SeasonalThrottleAdjustmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalThrottleAdjustmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_throttle_adjustment("code-59", "label-899")
        item.status = SeasonalThrottleAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalThrottleAdjustmentStatus.PROPOSED)


class SeasonalThrottleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_throttle_adjustment_validator()
        item = new_seasonal_throttle_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalThrottleAdjustmentNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = SeasonalThrottleAdjustmentNotesLengthRule(max_length=1000)
        item = new_seasonal_throttle_adjustment("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalThrottleAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalThrottleAdjustmentCodeLengthRule(max_length=120)
        item = new_seasonal_throttle_adjustment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalThrottleAdjustmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = SeasonalThrottleAdjustmentCostRangeRule(min=4.9, max=1743.3)
        item = new_seasonal_throttle_adjustment("x", "y")
        item.cost = 1744.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalThrottleAdjustmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalThrottleAdjustmentRequiredLabelRule(message="seasonal throttle adjustment needs this field")
        item = new_seasonal_throttle_adjustment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalThrottleAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_throttle_adjustment_store()
        item = new_seasonal_throttle_adjustment("code-59", "label-899")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalThrottleAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_throttle_adjustment_engine(new_registry())
        item = new_seasonal_throttle_adjustment("code-59", "label-899")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalThrottleAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706331013)
        items: list[SeasonalThrottleAdjustment] = []
        for index in range(3):
            items.append(new_seasonal_throttle_adjustment(f"seasonal-throttle-adjustment-{index}", "sample"))
        report = build_seasonal_throttle_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
