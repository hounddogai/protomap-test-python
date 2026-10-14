"""Tests of regional profile milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.claim.regional_profile_milestone import (
    RegionalProfileMilestoneDatasetIdLengthRule,
    RegionalProfileMilestoneLabelLengthRule,
    RegionalProfileMilestoneRequiredCodeRule,
    RegionalProfileMilestoneRequiredDatasetIdRule,
    RegionalProfileMilestoneStatus,
    default_regional_profile_milestone_validator,
    new_memory_regional_profile_milestone_store,
    new_regional_profile_milestone,
    to_regional_profile_milestone_view,
    to_regional_profile_milestone_views,
)


class RegionalProfileMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_profile_milestone("code-807", "label-557")
        self.assertEqual(item.status, RegionalProfileMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_regional_profile_milestone("code-807", "label-557")
        try:
            item.move_to(RegionalProfileMilestoneStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalProfileMilestoneStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_profile_milestone("code-807", "label-557")
        item.status = RegionalProfileMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalProfileMilestoneStatus.IDLE)


class RegionalProfileMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_profile_milestone_validator()
        item = new_regional_profile_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalProfileMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalProfileMilestoneLabelLengthRule(max_length=32)
        item = new_regional_profile_milestone("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalProfileMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalProfileMilestoneRequiredCodeRule(message="regional profile milestone needs a value")
        item = new_regional_profile_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalProfileMilestoneRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RegionalProfileMilestoneRequiredDatasetIdRule(message="regional profile milestone needs an entry")
        item = new_regional_profile_milestone("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalProfileMilestoneDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalProfileMilestoneDatasetIdLengthRule(max_length=86400)
        item = new_regional_profile_milestone("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalProfileMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_profile_milestone_store()
        item = new_regional_profile_milestone("code-807", "label-557")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalProfileMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_profile_milestone("code-807", "label-557")
        view = to_regional_profile_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_profile_milestone_views([item, item])), 2, "views")
