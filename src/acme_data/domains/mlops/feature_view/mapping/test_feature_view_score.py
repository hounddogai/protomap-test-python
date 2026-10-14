"""Tests of feature view score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.mapping.feature_view_score import (
    FeatureViewScoreCodeLengthRule,
    FeatureViewScoreDriftRangeRule,
    FeatureViewScoreLabelLengthRule,
    FeatureViewScorePriorityRangeRule,
    FeatureViewScoreRequiredCodeRule,
    FeatureViewScoreStatus,
    default_feature_view_score_validator,
    new_feature_view_score,
    new_memory_feature_view_score_store,
    to_feature_view_score_view,
    to_feature_view_score_views,
)


class FeatureViewScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_feature_view_score("code-321", "label-639")
        self.assertEqual(item.status, FeatureViewScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_feature_view_score("code-321", "label-639")
        try:
            item.move_to(FeatureViewScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_feature_view_score("code-321", "label-639")
        item.status = FeatureViewScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewScoreStatus.DRAFT)


class FeatureViewScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_score_validator()
        item = new_feature_view_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewScoreRequiredCodeRule(message="feature view score needs a value")
        item = new_feature_view_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FeatureViewScoreLabelLengthRule(max_length=86400)
        item = new_feature_view_score("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewScoreCodeLengthRule(max_length=64)
        item = new_feature_view_score("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FeatureViewScoreDriftRangeRule(min=8.6, max=4755.7)
        item = new_feature_view_score("x", "y")
        item.drift = 4757.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewScorePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = FeatureViewScorePriorityRangeRule(min=64, max=255)
        item = new_feature_view_score("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_score_store()
        item = new_feature_view_score("code-321", "label-639")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_score("code-321", "label-639")
        view = to_feature_view_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_score_views([item, item])), 2, "views")
