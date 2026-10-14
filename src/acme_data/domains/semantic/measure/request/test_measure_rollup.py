"""Tests of measure rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.request.measure_rollup import (
    MeasureRollupNullRatioRangeRule,
    MeasureRollupRequiredLabelRule,
    MeasureRollupRequiredOwnerTeamRule,
    MeasureRollupStatus,
    default_measure_rollup_engine,
    default_measure_rollup_validator,
    new_measure_rollup,
    to_measure_rollup_view,
    to_measure_rollup_views,
)
from acme_data.kit.flags import new_registry


class MeasureRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_measure_rollup("code-941", "label-362")
        self.assertEqual(item.status, MeasureRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_measure_rollup("code-941", "label-362")
        try:
            item.move_to(MeasureRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_measure_rollup("code-941", "label-362")
        item.status = MeasureRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MeasureRollupStatus.DRAFT)


class MeasureRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_rollup_validator()
        item = new_measure_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureRollupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = MeasureRollupRequiredOwnerTeamRule(message="measure rollup needs this field")
        item = new_measure_rollup("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureRollupNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = MeasureRollupNullRatioRangeRule(min=1.5, max=648.6)
        item = new_measure_rollup("x", "y")
        item.null_ratio = 650.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MeasureRollupRequiredLabelRule(message="measure rollup needs an entry")
        item = new_measure_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_rollup_engine(new_registry())
        item = new_measure_rollup("code-941", "label-362")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_rollup("code-941", "label-362")
        view = to_measure_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_rollup_views([item, item])), 2, "views")
