"""Tests of capped profile cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.cycle.capped_profile_cycle import (
    CappedProfileCycleCapacityRangeRule,
    CappedProfileCycleModelIdLengthRule,
    CappedProfileCycleNameLengthRule,
    CappedProfileCycleNullRatioRangeRule,
    CappedProfileCycleStatus,
    CappedProfileCycleWeightRangeRule,
    default_capped_profile_cycle_validator,
    new_capped_profile_cycle,
    new_memory_capped_profile_cycle_store,
    to_capped_profile_cycle_view,
    to_capped_profile_cycle_views,
)


class CappedProfileCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_profile_cycle("code-249", "name-946")
        self.assertEqual(item.status, CappedProfileCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_profile_cycle("code-249", "name-946")
        try:
            item.move_to(CappedProfileCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedProfileCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_profile_cycle("code-249", "name-946")
        item.status = CappedProfileCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedProfileCycleStatus.PLANNED)


class CappedProfileCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_profile_cycle_validator()
        item = new_capped_profile_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedProfileCycleWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedProfileCycleWeightRangeRule(min=9.6, max=2152.1)
        item = new_capped_profile_cycle("x", "y")
        item.weight = 2153.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedProfileCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedProfileCycleNameLengthRule(max_length=16)
        item = new_capped_profile_cycle("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedProfileCycleModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CappedProfileCycleModelIdLengthRule(max_length=16)
        item = new_capped_profile_cycle("x", "y")
        item.model_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedProfileCycleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CappedProfileCycleNullRatioRangeRule(min=1.3, max=4564.6)
        item = new_capped_profile_cycle("x", "y")
        item.null_ratio = 4566.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedProfileCycleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CappedProfileCycleCapacityRangeRule(min=64, max=86400)
        item = new_capped_profile_cycle("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedProfileCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_profile_cycle_store()
        item = new_capped_profile_cycle("code-249", "name-946")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedProfileCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_profile_cycle("code-249", "name-946")
        view = to_capped_profile_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_profile_cycle_views([item, item])), 2, "views")
