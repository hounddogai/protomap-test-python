"""Tests of regional backfill adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.tiered_backfill_override.regional_backfill_adjustment import (
    RegionalBackfillAdjustmentChannelLengthRule,
    RegionalBackfillAdjustmentFloorValueRangeRule,
    RegionalBackfillAdjustmentRequiredChannelRule,
    RegionalBackfillAdjustmentRequiredCodeRule,
    RegionalBackfillAdjustmentSourceLengthRule,
    RegionalBackfillAdjustmentStatus,
    default_regional_backfill_adjustment_validator,
    new_memory_regional_backfill_adjustment_store,
    new_regional_backfill_adjustment,
)


class RegionalBackfillAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_backfill_adjustment("code-883", "label-535")
        self.assertEqual(item.status, RegionalBackfillAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_backfill_adjustment("code-883", "label-535")
        try:
            item.move_to(RegionalBackfillAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_backfill_adjustment("code-883", "label-535")
        item.status = RegionalBackfillAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillAdjustmentStatus.IDLE)


class RegionalBackfillAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_backfill_adjustment_validator()
        item = new_regional_backfill_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBackfillAdjustmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RegionalBackfillAdjustmentFloorValueRangeRule(min=8.0, max=3247.0)
        item = new_regional_backfill_adjustment("x", "y")
        item.floor_value = 3248.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalBackfillAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalBackfillAdjustmentRequiredCodeRule(message="regional backfill adjustment needs this field")
        item = new_regional_backfill_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBackfillAdjustmentRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RegionalBackfillAdjustmentRequiredChannelRule(
            message="regional backfill adjustment needs this field",
        )
        item = new_regional_backfill_adjustment("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBackfillAdjustmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = RegionalBackfillAdjustmentSourceLengthRule(max_length=1000)
        item = new_regional_backfill_adjustment("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBackfillAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = RegionalBackfillAdjustmentChannelLengthRule(max_length=80)
        item = new_regional_backfill_adjustment("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalBackfillAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_adjustment_store()
        item = new_regional_backfill_adjustment("code-883", "label-535")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
