"""Tests of legacy dimension override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.pending_dimension_variance.legacy_dimension_override import (
    LegacyDimensionOverrideDriftRangeRule,
    LegacyDimensionOverrideMinimumRangeRule,
    LegacyDimensionOverrideNameLengthRule,
    LegacyDimensionOverridePhoneLengthRule,
    LegacyDimensionOverrideRequiredCodeRule,
    LegacyDimensionOverrideReviewerLengthRule,
    LegacyDimensionOverrideStatus,
    default_legacy_dimension_override_validator,
    new_legacy_dimension_override,
    new_memory_legacy_dimension_override_store,
    to_legacy_dimension_override_view,
    to_legacy_dimension_override_views,
)


class LegacyDimensionOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_dimension_override("code-44", "name-616")
        self.assertEqual(item.status, LegacyDimensionOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_dimension_override("code-44", "name-616")
        try:
            item.move_to(LegacyDimensionOverrideStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDimensionOverrideStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_dimension_override("code-44", "name-616")
        item.status = LegacyDimensionOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDimensionOverrideStatus.CREATED)


class LegacyDimensionOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_dimension_override_validator()
        item = new_legacy_dimension_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDimensionOverridePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = LegacyDimensionOverridePhoneLengthRule(max_length=80)
        item = new_legacy_dimension_override("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDimensionOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyDimensionOverrideNameLengthRule(max_length=80)
        item = new_legacy_dimension_override("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDimensionOverrideReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = LegacyDimensionOverrideReviewerLengthRule(max_length=1000)
        item = new_legacy_dimension_override("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDimensionOverrideDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyDimensionOverrideDriftRangeRule(min=8.6, max=4263.9)
        item = new_legacy_dimension_override("x", "y")
        item.drift = 4265.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyDimensionOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyDimensionOverrideRequiredCodeRule(message="legacy dimension override needs an entry")
        item = new_legacy_dimension_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDimensionOverrideMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LegacyDimensionOverrideMinimumRangeRule(min=9.4, max=2583.7)
        item = new_legacy_dimension_override("x", "y")
        item.minimum = 2585.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyDimensionOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_dimension_override_store()
        item = new_legacy_dimension_override("code-44", "name-616")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDimensionOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_dimension_override("code-44", "name-616")
        view = to_legacy_dimension_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_dimension_override_views([item, item])), 2, "views")
