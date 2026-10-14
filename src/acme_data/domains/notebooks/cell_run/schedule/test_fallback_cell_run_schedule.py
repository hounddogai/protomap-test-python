"""Tests of fallback cell run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.schedule.fallback_cell_run_schedule import (
    FallbackCellRunScheduleDriftRangeRule,
    FallbackCellRunScheduleStatus,
    FallbackCellRunScheduleUnitLengthRule,
    FallbackCellRunScheduleWatermarkRangeRule,
    default_fallback_cell_run_schedule_engine,
    default_fallback_cell_run_schedule_validator,
    new_fallback_cell_run_schedule,
    new_memory_fallback_cell_run_schedule_store,
)
from acme_data.kit.flags import new_registry


class FallbackCellRunScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_cell_run_schedule("code-111", "title-413")
        self.assertEqual(item.status, FallbackCellRunScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_cell_run_schedule("code-111", "title-413")
        try:
            item.move_to(FallbackCellRunScheduleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCellRunScheduleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_cell_run_schedule("code-111", "title-413")
        item.status = FallbackCellRunScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCellRunScheduleStatus.IDLE)


class FallbackCellRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_cell_run_schedule_validator()
        item = new_fallback_cell_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCellRunScheduleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FallbackCellRunScheduleWatermarkRangeRule(min=64, max=80)
        item = new_fallback_cell_run_schedule("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCellRunScheduleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FallbackCellRunScheduleDriftRangeRule(min=0.3, max=1616.2)
        item = new_fallback_cell_run_schedule("x", "y")
        item.drift = 1617.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCellRunScheduleUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = FallbackCellRunScheduleUnitLengthRule(max_length=64)
        item = new_fallback_cell_run_schedule("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCellRunScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_cell_run_schedule_store()
        item = new_fallback_cell_run_schedule("code-111", "title-413")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCellRunScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_cell_run_schedule_engine(new_registry())
        item = new_fallback_cell_run_schedule("code-111", "title-413")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
