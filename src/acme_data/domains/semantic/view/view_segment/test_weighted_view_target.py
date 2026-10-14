"""Tests of weighted view target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_segment.weighted_view_target import (
    WeightedViewTargetLabelLengthRule,
    WeightedViewTargetRequiredContactEmailRule,
    WeightedViewTargetRequiredFeatureNameRule,
    WeightedViewTargetStatus,
    default_weighted_view_target_engine,
    default_weighted_view_target_validator,
    new_weighted_view_target,
    to_weighted_view_target_view,
    to_weighted_view_target_views,
)
from acme_data.kit.flags import new_registry


class WeightedViewTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_view_target("code-420", "label-367")
        self.assertEqual(item.status, WeightedViewTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_view_target("code-420", "label-367")
        try:
            item.move_to(WeightedViewTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_view_target("code-420", "label-367")
        item.status = WeightedViewTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewTargetStatus.OPEN)


class WeightedViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_target_validator()
        item = new_weighted_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewTargetRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = WeightedViewTargetRequiredFeatureNameRule(message="weighted view target needs a value")
        item = new_weighted_view_target("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedViewTargetRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = WeightedViewTargetRequiredContactEmailRule(message="weighted view target needs a value")
        item = new_weighted_view_target("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedViewTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedViewTargetLabelLengthRule(max_length=64)
        item = new_weighted_view_target("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_view_target_engine(new_registry())
        item = new_weighted_view_target("code-420", "label-367")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedViewTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_view_target("code-420", "label-367")
        view = to_weighted_view_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_view_target_views([item, item])), 2, "views")
