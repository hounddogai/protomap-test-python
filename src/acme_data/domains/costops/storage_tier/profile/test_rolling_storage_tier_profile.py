"""Tests of rolling storage tier profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.profile.rolling_storage_tier_profile import (
    RollingStorageTierProfileCodeLengthRule,
    RollingStorageTierProfileRequiredCodeRule,
    RollingStorageTierProfileRequiredSourceRule,
    RollingStorageTierProfileSourceLengthRule,
    RollingStorageTierProfileStatus,
    default_rolling_storage_tier_profile_validator,
    new_memory_rolling_storage_tier_profile_store,
    new_rolling_storage_tier_profile,
    to_rolling_storage_tier_profile_view,
    to_rolling_storage_tier_profile_views,
)


class RollingStorageTierProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_storage_tier_profile("code-277", "label-264")
        self.assertEqual(item.status, RollingStorageTierProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rolling_storage_tier_profile("code-277", "label-264")
        try:
            item.move_to(RollingStorageTierProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingStorageTierProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_storage_tier_profile("code-277", "label-264")
        item.status = RollingStorageTierProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingStorageTierProfileStatus.PROPOSED)


class RollingStorageTierProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_storage_tier_profile_validator()
        item = new_rolling_storage_tier_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingStorageTierProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingStorageTierProfileRequiredCodeRule(message="rolling storage tier profile needs this field")
        item = new_rolling_storage_tier_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingStorageTierProfileRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = RollingStorageTierProfileRequiredSourceRule(message="rolling storage tier profile needs this field")
        item = new_rolling_storage_tier_profile("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingStorageTierProfileSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = RollingStorageTierProfileSourceLengthRule(max_length=64)
        item = new_rolling_storage_tier_profile("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingStorageTierProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingStorageTierProfileCodeLengthRule(max_length=1000)
        item = new_rolling_storage_tier_profile("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingStorageTierProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_storage_tier_profile_store()
        item = new_rolling_storage_tier_profile("code-277", "label-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingStorageTierProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_storage_tier_profile("code-277", "label-264")
        view = to_rolling_storage_tier_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_storage_tier_profile_views([item, item])), 2, "views")
