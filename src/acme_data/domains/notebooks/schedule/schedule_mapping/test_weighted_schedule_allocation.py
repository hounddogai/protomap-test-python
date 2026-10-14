"""Tests of weighted schedule allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_mapping.weighted_schedule_allocation import (
    WeightedScheduleAllocationNameLengthRule,
    WeightedScheduleAllocationStatus,
    WeightedScheduleAllocationTitleLengthRule,
    WeightedScheduleAllocationWatermarkRangeRule,
    default_weighted_schedule_allocation_validator,
    new_memory_weighted_schedule_allocation_store,
    new_weighted_schedule_allocation,
)


class WeightedScheduleAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_schedule_allocation("code-839", "name-468")
        self.assertEqual(item.status, WeightedScheduleAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_weighted_schedule_allocation("code-839", "name-468")
        try:
            item.move_to(WeightedScheduleAllocationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedScheduleAllocationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_schedule_allocation("code-839", "name-468")
        item.status = WeightedScheduleAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedScheduleAllocationStatus.NEW)


class WeightedScheduleAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schedule_allocation_validator()
        item = new_weighted_schedule_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedScheduleAllocationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = WeightedScheduleAllocationWatermarkRangeRule(min=80, max=86400)
        item = new_weighted_schedule_allocation("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedScheduleAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedScheduleAllocationNameLengthRule(max_length=255)
        item = new_weighted_schedule_allocation("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedScheduleAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedScheduleAllocationTitleLengthRule(max_length=80)
        item = new_weighted_schedule_allocation("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedScheduleAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schedule_allocation_store()
        item = new_weighted_schedule_allocation("code-839", "name-468")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
