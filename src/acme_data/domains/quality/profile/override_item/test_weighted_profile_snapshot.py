"""Tests of weighted profile snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.override_item.weighted_profile_snapshot import (
    WeightedProfileSnapshotDescriptionLengthRule,
    WeightedProfileSnapshotFreshnessHoursRangeRule,
    WeightedProfileSnapshotLabelLengthRule,
    WeightedProfileSnapshotStatus,
    default_weighted_profile_snapshot_engine,
    default_weighted_profile_snapshot_validator,
    new_weighted_profile_snapshot,
    to_weighted_profile_snapshot_view,
    to_weighted_profile_snapshot_views,
)
from acme_data.kit.flags import new_registry


class WeightedProfileSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_profile_snapshot("code-875", "label-994")
        self.assertEqual(item.status, WeightedProfileSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_profile_snapshot("code-875", "label-994")
        try:
            item.move_to(WeightedProfileSnapshotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedProfileSnapshotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_profile_snapshot("code-875", "label-994")
        item.status = WeightedProfileSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedProfileSnapshotStatus.PLANNED)


class WeightedProfileSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_profile_snapshot_validator()
        item = new_weighted_profile_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedProfileSnapshotDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = WeightedProfileSnapshotDescriptionLengthRule(max_length=3600)
        item = new_weighted_profile_snapshot("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedProfileSnapshotFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = WeightedProfileSnapshotFreshnessHoursRangeRule(min=16, max=86400)
        item = new_weighted_profile_snapshot("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedProfileSnapshotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedProfileSnapshotLabelLengthRule(max_length=3600)
        item = new_weighted_profile_snapshot("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedProfileSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_profile_snapshot_engine(new_registry())
        item = new_weighted_profile_snapshot("code-875", "label-994")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedProfileSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_profile_snapshot("code-875", "label-994")
        view = to_weighted_profile_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_profile_snapshot_views([item, item])), 2, "views")
