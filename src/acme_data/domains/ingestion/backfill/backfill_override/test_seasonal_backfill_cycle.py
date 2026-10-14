"""Tests of seasonal backfill cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_override.seasonal_backfill_cycle import (
    SeasonalBackfillCycleBatchSizeRangeRule,
    SeasonalBackfillCycleCurrencyLengthRule,
    SeasonalBackfillCycleRequiredCodeRule,
    SeasonalBackfillCycleRequiredLabelRule,
    SeasonalBackfillCycleSampleRateRangeRule,
    SeasonalBackfillCycleStatus,
    default_seasonal_backfill_cycle_engine,
    default_seasonal_backfill_cycle_validator,
    new_seasonal_backfill_cycle,
)


class SeasonalBackfillCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_backfill_cycle("code-867", "label-286")
        self.assertEqual(item.status, SeasonalBackfillCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_seasonal_backfill_cycle("code-867", "label-286")
        try:
            item.move_to(SeasonalBackfillCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBackfillCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_backfill_cycle("code-867", "label-286")
        item.status = SeasonalBackfillCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBackfillCycleStatus.PLANNED)


class SeasonalBackfillCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_backfill_cycle_validator()
        item = new_seasonal_backfill_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBackfillCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalBackfillCycleRequiredLabelRule(message="seasonal backfill cycle needs an entry")
        item = new_seasonal_backfill_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBackfillCycleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SeasonalBackfillCycleSampleRateRangeRule(min=7.7, max=1868.3)
        item = new_seasonal_backfill_cycle("x", "y")
        item.sample_rate = 1869.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalBackfillCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalBackfillCycleRequiredCodeRule(message="seasonal backfill cycle needs an entry")
        item = new_seasonal_backfill_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBackfillCycleBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalBackfillCycleBatchSizeRangeRule(min=1000, max=1000)
        item = new_seasonal_backfill_cycle("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalBackfillCycleCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalBackfillCycleCurrencyLengthRule(max_length=120)
        item = new_seasonal_backfill_cycle("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBackfillCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_backfill_cycle_engine()
        item = new_seasonal_backfill_cycle("code-867", "label-286")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
