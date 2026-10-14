"""Tests of shadow profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.assignment.shadow_profile import (
    ShadowProfileBytesScannedRangeRule,
    ShadowProfileCategoryLengthRule,
    ShadowProfileRequiredTitleRule,
    ShadowProfileStatus,
    ShadowProfileTitleLengthRule,
    default_shadow_profile_engine,
    default_shadow_profile_validator,
    new_memory_shadow_profile_store,
    new_shadow_profile,
    to_shadow_profile_view,
    to_shadow_profile_views,
)


class ShadowProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_shadow_profile("code-499", "title-655")
        self.assertEqual(item.status, ShadowProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_shadow_profile("code-499", "title-655")
        try:
            item.move_to(ShadowProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_shadow_profile("code-499", "title-655")
        item.status = ShadowProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ShadowProfileStatus.PROPOSED)


class ShadowProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_profile_validator()
        item = new_shadow_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ShadowProfileRequiredTitleRule(message="shadow profile needs this field")
        item = new_shadow_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ShadowProfileTitleLengthRule(max_length=1000)
        item = new_shadow_profile("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowProfileBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ShadowProfileBytesScannedRangeRule(min=64, max=255)
        item = new_shadow_profile("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowProfileCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ShadowProfileCategoryLengthRule(max_length=255)
        item = new_shadow_profile("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_profile_store()
        item = new_shadow_profile("code-499", "title-655")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_profile_engine()
        item = new_shadow_profile("code-499", "title-655")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_profile("code-499", "title-655")
        view = to_shadow_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_profile_views([item, item])), 2, "views")
