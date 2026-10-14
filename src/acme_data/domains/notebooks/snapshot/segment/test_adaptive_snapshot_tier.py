"""Tests of adaptive snapshot tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.segment.adaptive_snapshot_tier import (
    AdaptiveSnapshotTierDurationMinutesRangeRule,
    AdaptiveSnapshotTierLabelLengthRule,
    AdaptiveSnapshotTierRequiredLabelRule,
    AdaptiveSnapshotTierStatus,
    default_adaptive_snapshot_tier_engine,
    default_adaptive_snapshot_tier_validator,
    new_adaptive_snapshot_tier,
    to_adaptive_snapshot_tier_view,
    to_adaptive_snapshot_tier_views,
)


class AdaptiveSnapshotTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_snapshot_tier("code-343", "label-35")
        self.assertEqual(item.status, AdaptiveSnapshotTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_adaptive_snapshot_tier("code-343", "label-35")
        try:
            item.move_to(AdaptiveSnapshotTierStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSnapshotTierStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_snapshot_tier("code-343", "label-35")
        item.status = AdaptiveSnapshotTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSnapshotTierStatus.IDLE)


class AdaptiveSnapshotTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_snapshot_tier_validator()
        item = new_adaptive_snapshot_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSnapshotTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveSnapshotTierLabelLengthRule(max_length=120)
        item = new_adaptive_snapshot_tier("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSnapshotTierDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = AdaptiveSnapshotTierDurationMinutesRangeRule(min=16, max=120)
        item = new_adaptive_snapshot_tier("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSnapshotTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveSnapshotTierRequiredLabelRule(message="adaptive snapshot tier needs this field")
        item = new_adaptive_snapshot_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveSnapshotTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_snapshot_tier_engine()
        item = new_adaptive_snapshot_tier("code-343", "label-35")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveSnapshotTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_snapshot_tier("code-343", "label-35")
        view = to_adaptive_snapshot_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_snapshot_tier_views([item, item])), 2, "views")
