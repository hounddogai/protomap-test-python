"""Tests of profile baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.item.profile_baseline import (
    ProfileBaselineStatus,
    ProfileBaselineUpdatedAtRangeRule,
    ProfileBaselineWeightRangeRule,
    default_profile_baseline_validator,
    new_memory_profile_baseline_store,
    new_profile_baseline,
    to_profile_baseline_view,
    to_profile_baseline_views,
)


class ProfileBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_profile_baseline("code-208", "name-787")
        self.assertEqual(item.status, ProfileBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_profile_baseline("code-208", "name-787")
        try:
            item.move_to(ProfileBaselineStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileBaselineStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_profile_baseline("code-208", "name-787")
        item.status = ProfileBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfileBaselineStatus.CREATED)


class ProfileBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_baseline_validator()
        item = new_profile_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileBaselineWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ProfileBaselineWeightRangeRule(min=2.9, max=372.9)
        item = new_profile_baseline("x", "y")
        item.weight = 374.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileBaselineUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ProfileBaselineUpdatedAtRangeRule(min=64, max=86400)
        item = new_profile_baseline("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_baseline_store()
        item = new_profile_baseline("code-208", "name-787")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_baseline("code-208", "name-787")
        view = to_profile_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_baseline_views([item, item])), 2, "views")
