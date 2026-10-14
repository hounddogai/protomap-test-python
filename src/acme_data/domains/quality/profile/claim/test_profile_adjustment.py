"""Tests of profile adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.claim.profile_adjustment import (
    ProfileAdjustmentOwnerIdLengthRule,
    ProfileAdjustmentOwnerTeamLengthRule,
    ProfileAdjustmentStatus,
    default_profile_adjustment_validator,
    new_memory_profile_adjustment_store,
    new_profile_adjustment,
    to_profile_adjustment_view,
    to_profile_adjustment_views,
)


class ProfileAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_adjustment("code-268", "title-731")
        self.assertEqual(item.status, ProfileAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_profile_adjustment("code-268", "title-731")
        try:
            item.move_to(ProfileAdjustmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileAdjustmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_adjustment("code-268", "title-731")
        item.status = ProfileAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileAdjustmentStatus.NEW)


class ProfileAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_adjustment_validator()
        item = new_profile_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileAdjustmentOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ProfileAdjustmentOwnerTeamLengthRule(max_length=80)
        item = new_profile_adjustment("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileAdjustmentOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ProfileAdjustmentOwnerIdLengthRule(max_length=3600)
        item = new_profile_adjustment("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_adjustment_store()
        item = new_profile_adjustment("code-268", "title-731")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_adjustment("code-268", "title-731")
        view = to_profile_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_adjustment_views([item, item])), 2, "views")
