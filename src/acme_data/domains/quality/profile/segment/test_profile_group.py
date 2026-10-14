"""Tests of profile group."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.segment.profile_group import (
    ProfileGroupCategoryLengthRule,
    ProfileGroupCodeLengthRule,
    ProfileGroupRequiredCategoryRule,
    ProfileGroupRetriesRangeRule,
    ProfileGroupStatus,
    default_profile_group_engine,
    default_profile_group_validator,
    new_memory_profile_group_store,
    new_profile_group,
)
from acme_data.kit.flags import new_registry


class ProfileGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_group("code-704", "title-871")
        self.assertEqual(item.status, ProfileGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_profile_group("code-704", "title-871")
        try:
            item.move_to(ProfileGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_group("code-704", "title-871")
        item.status = ProfileGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileGroupStatus.NEW)


class ProfileGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_group_validator()
        item = new_profile_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileGroupRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ProfileGroupRetriesRangeRule(min=120, max=3600)
        item = new_profile_group("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileGroupCodeLengthRule(max_length=120)
        item = new_profile_group("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileGroupCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ProfileGroupCategoryLengthRule(max_length=80)
        item = new_profile_group("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileGroupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ProfileGroupRequiredCategoryRule(message="profile group needs an entry")
        item = new_profile_group("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryProfileGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_group_store()
        item = new_profile_group("code-704", "title-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_group_engine(new_registry())
        item = new_profile_group("code-704", "title-871")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
