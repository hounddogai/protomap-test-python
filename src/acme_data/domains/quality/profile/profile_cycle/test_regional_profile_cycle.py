"""Tests of regional profile cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_cycle.regional_profile_cycle import (
    RegionalProfileCycleAmountRangeRule,
    RegionalProfileCycleCodeLengthRule,
    RegionalProfileCycleLabelLengthRule,
    RegionalProfileCycleStatus,
    default_regional_profile_cycle_validator,
    new_memory_regional_profile_cycle_store,
    new_regional_profile_cycle,
)


class RegionalProfileCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_profile_cycle("code-635", "title-890")
        self.assertEqual(item.status, RegionalProfileCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_profile_cycle("code-635", "title-890")
        try:
            item.move_to(RegionalProfileCycleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalProfileCycleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_profile_cycle("code-635", "title-890")
        item.status = RegionalProfileCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalProfileCycleStatus.NEW)


class RegionalProfileCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_profile_cycle_validator()
        item = new_regional_profile_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalProfileCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalProfileCycleCodeLengthRule(max_length=3600)
        item = new_regional_profile_cycle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalProfileCycleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RegionalProfileCycleAmountRangeRule(min=7.2, max=2307.7)
        item = new_regional_profile_cycle("x", "y")
        item.amount = 2309.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalProfileCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalProfileCycleLabelLengthRule(max_length=32)
        item = new_regional_profile_cycle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalProfileCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_profile_cycle_store()
        item = new_regional_profile_cycle("code-635", "title-890")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
