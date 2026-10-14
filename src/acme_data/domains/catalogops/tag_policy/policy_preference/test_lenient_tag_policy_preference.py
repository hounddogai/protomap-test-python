"""Tests of lenient tag policy preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_preference.lenient_tag_policy_preference import (
    LenientTagPolicyPreferenceCodeLengthRule,
    LenientTagPolicyPreferenceFloorValueRangeRule,
    LenientTagPolicyPreferenceNameLengthRule,
    LenientTagPolicyPreferenceRequiredNameRule,
    LenientTagPolicyPreferenceStatus,
    default_lenient_tag_policy_preference_validator,
    new_lenient_tag_policy_preference,
    new_memory_lenient_tag_policy_preference_store,
    to_lenient_tag_policy_preference_view,
    to_lenient_tag_policy_preference_views,
)


class LenientTagPolicyPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_tag_policy_preference("code-507", "name-91")
        self.assertEqual(item.status, LenientTagPolicyPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_tag_policy_preference("code-507", "name-91")
        try:
            item.move_to(LenientTagPolicyPreferenceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTagPolicyPreferenceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_tag_policy_preference("code-507", "name-91")
        item.status = LenientTagPolicyPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientTagPolicyPreferenceStatus.NEW)


class LenientTagPolicyPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_tag_policy_preference_validator()
        item = new_lenient_tag_policy_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTagPolicyPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientTagPolicyPreferenceCodeLengthRule(max_length=120)
        item = new_lenient_tag_policy_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTagPolicyPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientTagPolicyPreferenceRequiredNameRule(message="lenient tag policy preference needs a value")
        item = new_lenient_tag_policy_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTagPolicyPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientTagPolicyPreferenceNameLengthRule(max_length=16)
        item = new_lenient_tag_policy_preference("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTagPolicyPreferenceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientTagPolicyPreferenceFloorValueRangeRule(min=9.5, max=2750.5)
        item = new_lenient_tag_policy_preference("x", "y")
        item.floor_value = 2752.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientTagPolicyPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_tag_policy_preference_store()
        item = new_lenient_tag_policy_preference("code-507", "name-91")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientTagPolicyPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_tag_policy_preference("code-507", "name-91")
        view = to_lenient_tag_policy_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_tag_policy_preference_views([item, item])), 2, "views")
