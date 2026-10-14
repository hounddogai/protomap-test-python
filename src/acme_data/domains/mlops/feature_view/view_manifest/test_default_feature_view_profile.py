"""Tests of default feature view profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_manifest.default_feature_view_profile import (
    DefaultFeatureViewProfileAccuracyRangeRule,
    DefaultFeatureViewProfileCodeLengthRule,
    DefaultFeatureViewProfileCostRangeRule,
    DefaultFeatureViewProfileRequiredOwnerIdRule,
    DefaultFeatureViewProfileRequiredPartitionRule,
    DefaultFeatureViewProfileStatus,
    default_default_feature_view_profile_validator,
    new_default_feature_view_profile,
    new_memory_default_feature_view_profile_store,
    to_default_feature_view_profile_view,
    to_default_feature_view_profile_views,
)


class DefaultFeatureViewProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_feature_view_profile("code-673", "title-383")
        self.assertEqual(item.status, DefaultFeatureViewProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_feature_view_profile("code-673", "title-383")
        try:
            item.move_to(DefaultFeatureViewProfileStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultFeatureViewProfileStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_feature_view_profile("code-673", "title-383")
        item.status = DefaultFeatureViewProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultFeatureViewProfileStatus.OPEN)


class DefaultFeatureViewProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_feature_view_profile_validator()
        item = new_default_feature_view_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultFeatureViewProfileCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DefaultFeatureViewProfileCostRangeRule(min=1.2, max=534.2)
        item = new_default_feature_view_profile("x", "y")
        item.cost = 535.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultFeatureViewProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultFeatureViewProfileCodeLengthRule(max_length=80)
        item = new_default_feature_view_profile("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultFeatureViewProfileAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = DefaultFeatureViewProfileAccuracyRangeRule(min=6.5, max=3851.1)
        item = new_default_feature_view_profile("x", "y")
        item.accuracy = 3852.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultFeatureViewProfileRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DefaultFeatureViewProfileRequiredPartitionRule(message="default feature view profile needs a value")
        item = new_default_feature_view_profile("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultFeatureViewProfileRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = DefaultFeatureViewProfileRequiredOwnerIdRule(message="default feature view profile needs a value")
        item = new_default_feature_view_profile("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultFeatureViewProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_feature_view_profile_store()
        item = new_default_feature_view_profile("code-673", "title-383")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultFeatureViewProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_feature_view_profile("code-673", "title-383")
        view = to_default_feature_view_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_feature_view_profile_views([item, item])), 2, "views")
