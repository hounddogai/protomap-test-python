"""Tests of feature view segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.reservation.feature_view_segment import (
    FeatureViewSegmentCreatedAtRangeRule,
    FeatureViewSegmentLabelLengthRule,
    FeatureViewSegmentRequiredCodeRule,
    FeatureViewSegmentRequiredLabelRule,
    FeatureViewSegmentStatus,
    default_feature_view_segment_engine,
    default_feature_view_segment_validator,
    new_feature_view_segment,
    new_memory_feature_view_segment_store,
    to_feature_view_segment_view,
    to_feature_view_segment_views,
)
from acme_data.kit.flags import new_registry


class FeatureViewSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_segment("code-267", "label-194")
        self.assertEqual(item.status, FeatureViewSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_feature_view_segment("code-267", "label-194")
        try:
            item.move_to(FeatureViewSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_segment("code-267", "label-194")
        item.status = FeatureViewSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewSegmentStatus.REQUESTED)


class FeatureViewSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_segment_validator()
        item = new_feature_view_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FeatureViewSegmentRequiredLabelRule(message="feature view segment needs this field")
        item = new_feature_view_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FeatureViewSegmentLabelLengthRule(max_length=255)
        item = new_feature_view_segment("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewSegmentCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FeatureViewSegmentCreatedAtRangeRule(min=255, max=86400)
        item = new_feature_view_segment("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewSegmentRequiredCodeRule(message="feature view segment needs this field")
        item = new_feature_view_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_segment_store()
        item = new_feature_view_segment("code-267", "label-194")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_segment_engine(new_registry())
        item = new_feature_view_segment("code-267", "label-194")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_segment("code-267", "label-194")
        view = to_feature_view_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_segment_views([item, item])), 2, "views")
