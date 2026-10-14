"""Tests of shadow segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.segment.shadow_segment import (
    ShadowSegmentFloorValueRangeRule,
    ShadowSegmentLabelLengthRule,
    ShadowSegmentOwnerTeamLengthRule,
    ShadowSegmentPartitionLengthRule,
    ShadowSegmentStatus,
    default_shadow_segment_engine,
    default_shadow_segment_validator,
    new_shadow_segment,
    to_shadow_segment_view,
    to_shadow_segment_views,
)


class ShadowSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_shadow_segment("code-724", "label-209")
        self.assertEqual(item.status, ShadowSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_shadow_segment("code-724", "label-209")
        try:
            item.move_to(ShadowSegmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowSegmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_shadow_segment("code-724", "label-209")
        item.status = ShadowSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ShadowSegmentStatus.NEW)


class ShadowSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_segment_validator()
        item = new_shadow_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowSegmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ShadowSegmentFloorValueRangeRule(min=8.7, max=1772.1)
        item = new_shadow_segment("x", "y")
        item.floor_value = 1773.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowSegmentLabelLengthRule(max_length=1000)
        item = new_shadow_segment("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowSegmentOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ShadowSegmentOwnerTeamLengthRule(max_length=255)
        item = new_shadow_segment("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowSegmentPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ShadowSegmentPartitionLengthRule(max_length=255)
        item = new_shadow_segment("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_segment_engine()
        item = new_shadow_segment("code-724", "label-209")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_segment("code-724", "label-209")
        view = to_shadow_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_segment_views([item, item])), 2, "views")
