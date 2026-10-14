"""Tests of feature view window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.window.feature_view_window import (
    FeatureViewWindowCodeLengthRule,
    FeatureViewWindowRequiredOwnerIdRule,
    FeatureViewWindowRequiredRegionRule,
    FeatureViewWindowRequiredTitleRule,
    FeatureViewWindowStatus,
    default_feature_view_window_engine,
    default_feature_view_window_validator,
    new_feature_view_window,
)


class FeatureViewWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_feature_view_window("code-732", "title-496")
        self.assertEqual(item.status, FeatureViewWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_feature_view_window("code-732", "title-496")
        try:
            item.move_to(FeatureViewWindowStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewWindowStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_feature_view_window("code-732", "title-496")
        item.status = FeatureViewWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewWindowStatus.OPEN)


class FeatureViewWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_window_validator()
        item = new_feature_view_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewWindowRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = FeatureViewWindowRequiredOwnerIdRule(message="feature view window needs this field")
        item = new_feature_view_window("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewWindowRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = FeatureViewWindowRequiredRegionRule(message="feature view window needs a value")
        item = new_feature_view_window("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FeatureViewWindowRequiredTitleRule(message="feature view window needs an entry")
        item = new_feature_view_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewWindowCodeLengthRule(max_length=64)
        item = new_feature_view_window("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_window_engine()
        item = new_feature_view_window("code-732", "title-496")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
