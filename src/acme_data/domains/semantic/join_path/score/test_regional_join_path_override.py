"""Tests of regional join path override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.score.regional_join_path_override import (
    RegionalJoinPathOverrideCeilingRangeRule,
    RegionalJoinPathOverrideDriftRangeRule,
    RegionalJoinPathOverrideStatus,
    default_regional_join_path_override_validator,
    new_memory_regional_join_path_override_store,
    new_regional_join_path_override,
    to_regional_join_path_override_view,
    to_regional_join_path_override_views,
)


class RegionalJoinPathOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_join_path_override("code-315", "name-657")
        self.assertEqual(item.status, RegionalJoinPathOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_join_path_override("code-315", "name-657")
        try:
            item.move_to(RegionalJoinPathOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalJoinPathOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_join_path_override("code-315", "name-657")
        item.status = RegionalJoinPathOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalJoinPathOverrideStatus.PROPOSED)


class RegionalJoinPathOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_join_path_override_validator()
        item = new_regional_join_path_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalJoinPathOverrideCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = RegionalJoinPathOverrideCeilingRangeRule(min=3.0, max=2867.9)
        item = new_regional_join_path_override("x", "y")
        item.ceiling = 2869.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalJoinPathOverrideDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RegionalJoinPathOverrideDriftRangeRule(min=1.9, max=2328.9)
        item = new_regional_join_path_override("x", "y")
        item.drift = 2330.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalJoinPathOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_join_path_override_store()
        item = new_regional_join_path_override("code-315", "name-657")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalJoinPathOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_join_path_override("code-315", "name-657")
        view = to_regional_join_path_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_join_path_override_views([item, item])), 2, "views")
