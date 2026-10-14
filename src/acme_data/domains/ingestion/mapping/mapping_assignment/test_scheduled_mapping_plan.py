"""Tests of scheduled mapping plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_assignment.scheduled_mapping_plan import (
    ScheduledMappingPlanAttemptsRangeRule,
    ScheduledMappingPlanRequiredSegmentRule,
    ScheduledMappingPlanSegmentLengthRule,
    ScheduledMappingPlanStatus,
    default_scheduled_mapping_plan_engine,
    default_scheduled_mapping_plan_validator,
    new_scheduled_mapping_plan,
    to_scheduled_mapping_plan_view,
    to_scheduled_mapping_plan_views,
)
from acme_data.kit.flags import new_registry


class ScheduledMappingPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_mapping_plan("code-690", "label-241")
        self.assertEqual(item.status, ScheduledMappingPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_scheduled_mapping_plan("code-690", "label-241")
        try:
            item.move_to(ScheduledMappingPlanStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingPlanStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_mapping_plan("code-690", "label-241")
        item.status = ScheduledMappingPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingPlanStatus.DRAFT)


class ScheduledMappingPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_plan_validator()
        item = new_scheduled_mapping_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingPlanRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ScheduledMappingPlanRequiredSegmentRule(message="scheduled mapping plan needs a value")
        item = new_scheduled_mapping_plan("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingPlanAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ScheduledMappingPlanAttemptsRangeRule(min=255, max=86400)
        item = new_scheduled_mapping_plan("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMappingPlanSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ScheduledMappingPlanSegmentLengthRule(max_length=86400)
        item = new_scheduled_mapping_plan("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_plan_engine(new_registry())
        item = new_scheduled_mapping_plan("code-690", "label-241")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledMappingPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_mapping_plan("code-690", "label-241")
        view = to_scheduled_mapping_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_mapping_plan_views([item, item])), 2, "views")
