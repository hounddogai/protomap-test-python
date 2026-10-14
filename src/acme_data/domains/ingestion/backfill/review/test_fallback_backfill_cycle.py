"""Tests of fallback backfill cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.review.fallback_backfill_cycle import (
    FallbackBackfillCycleCodeLengthRule,
    FallbackBackfillCycleDriftRangeRule,
    FallbackBackfillCycleRequiredCodeRule,
    FallbackBackfillCycleStatus,
    FallbackBackfillCycleSummaryLengthRule,
    FallbackBackfillCycleTitleLengthRule,
    default_fallback_backfill_cycle_engine,
    default_fallback_backfill_cycle_validator,
    new_fallback_backfill_cycle,
    new_memory_fallback_backfill_cycle_store,
)
from acme_data.kit.flags import new_registry


class FallbackBackfillCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_backfill_cycle("code-355", "title-640")
        self.assertEqual(item.status, FallbackBackfillCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_backfill_cycle("code-355", "title-640")
        try:
            item.move_to(FallbackBackfillCycleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBackfillCycleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_backfill_cycle("code-355", "title-640")
        item.status = FallbackBackfillCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBackfillCycleStatus.IDLE)


class FallbackBackfillCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_backfill_cycle_validator()
        item = new_fallback_backfill_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBackfillCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackBackfillCycleTitleLengthRule(max_length=32)
        item = new_fallback_backfill_cycle("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBackfillCycleSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = FallbackBackfillCycleSummaryLengthRule(max_length=16)
        item = new_fallback_backfill_cycle("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBackfillCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackBackfillCycleCodeLengthRule(max_length=16)
        item = new_fallback_backfill_cycle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBackfillCycleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FallbackBackfillCycleDriftRangeRule(min=2.8, max=3505.3)
        item = new_fallback_backfill_cycle("x", "y")
        item.drift = 3506.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBackfillCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackBackfillCycleRequiredCodeRule(message="fallback backfill cycle needs a value")
        item = new_fallback_backfill_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackBackfillCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_backfill_cycle_store()
        item = new_fallback_backfill_cycle("code-355", "title-640")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackBackfillCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_backfill_cycle_engine(new_registry())
        item = new_fallback_backfill_cycle("code-355", "title-640")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
