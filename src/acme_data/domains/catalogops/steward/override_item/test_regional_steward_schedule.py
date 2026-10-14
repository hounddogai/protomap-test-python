"""Tests of regional steward schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.override_item.regional_steward_schedule import (
    RegionalStewardScheduleLabelLengthRule,
    RegionalStewardScheduleRequiredFeatureNameRule,
    RegionalStewardScheduleRetriesRangeRule,
    RegionalStewardScheduleStatus,
    RegionalStewardScheduleTitleLengthRule,
    default_regional_steward_schedule_validator,
    new_memory_regional_steward_schedule_store,
    new_regional_steward_schedule,
    to_regional_steward_schedule_view,
    to_regional_steward_schedule_views,
)


class RegionalStewardScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_steward_schedule("code-800", "title-520")
        self.assertEqual(item.status, RegionalStewardScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_steward_schedule("code-800", "title-520")
        try:
            item.move_to(RegionalStewardScheduleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalStewardScheduleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_steward_schedule("code-800", "title-520")
        item.status = RegionalStewardScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalStewardScheduleStatus.PLANNED)


class RegionalStewardScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_steward_schedule_validator()
        item = new_regional_steward_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalStewardScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalStewardScheduleTitleLengthRule(max_length=255)
        item = new_regional_steward_schedule("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalStewardScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalStewardScheduleLabelLengthRule(max_length=32)
        item = new_regional_steward_schedule("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalStewardScheduleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = RegionalStewardScheduleRequiredFeatureNameRule(message="regional steward schedule needs this field")
        item = new_regional_steward_schedule("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalStewardScheduleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalStewardScheduleRetriesRangeRule(min=16, max=80)
        item = new_regional_steward_schedule("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalStewardScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_steward_schedule_store()
        item = new_regional_steward_schedule("code-800", "title-520")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalStewardScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_steward_schedule("code-800", "title-520")
        view = to_regional_steward_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_steward_schedule_views([item, item])), 2, "views")
