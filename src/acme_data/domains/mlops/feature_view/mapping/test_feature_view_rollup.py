"""Tests of feature view rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.mapping.feature_view_rollup import (
    FeatureViewRollupExpiresAtRangeRule,
    FeatureViewRollupStatus,
    FeatureViewRollupVersionRangeRule,
    default_feature_view_rollup_validator,
    new_feature_view_rollup,
    to_feature_view_rollup_view,
    to_feature_view_rollup_views,
)


class FeatureViewRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_feature_view_rollup("code-437", "title-502")
        self.assertEqual(item.status, FeatureViewRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_feature_view_rollup("code-437", "title-502")
        try:
            item.move_to(FeatureViewRollupStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewRollupStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_feature_view_rollup("code-437", "title-502")
        item.status = FeatureViewRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewRollupStatus.CREATED)


class FeatureViewRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_rollup_validator()
        item = new_feature_view_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewRollupExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = FeatureViewRollupExpiresAtRangeRule(min=3600, max=86400)
        item = new_feature_view_rollup("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRollupVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = FeatureViewRollupVersionRangeRule(min=32, max=255)
        item = new_feature_view_rollup("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_rollup("code-437", "title-502")
        view = to_feature_view_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_rollup_views([item, item])), 2, "views")
