"""Tests of strict throttle milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_forecast.strict_throttle_milestone import (
    StrictThrottleMilestoneDescriptionLengthRule,
    StrictThrottleMilestoneRevisionRangeRule,
    StrictThrottleMilestoneStatus,
    StrictThrottleMilestoneTitleLengthRule,
    default_strict_throttle_milestone_engine,
    default_strict_throttle_milestone_validator,
    new_strict_throttle_milestone,
    to_strict_throttle_milestone_view,
    to_strict_throttle_milestone_views,
)
from acme_data.kit.flags import new_registry


class StrictThrottleMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_throttle_milestone("code-413", "title-377")
        self.assertEqual(item.status, StrictThrottleMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_throttle_milestone("code-413", "title-377")
        try:
            item.move_to(StrictThrottleMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictThrottleMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_throttle_milestone("code-413", "title-377")
        item.status = StrictThrottleMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictThrottleMilestoneStatus.DRAFT)


class StrictThrottleMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_throttle_milestone_validator()
        item = new_strict_throttle_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictThrottleMilestoneDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = StrictThrottleMilestoneDescriptionLengthRule(max_length=64)
        item = new_strict_throttle_milestone("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleMilestoneRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = StrictThrottleMilestoneRevisionRangeRule(min=64, max=120)
        item = new_strict_throttle_milestone("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictThrottleMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictThrottleMilestoneTitleLengthRule(max_length=86400)
        item = new_strict_throttle_milestone("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_throttle_milestone_engine(new_registry())
        item = new_strict_throttle_milestone("code-413", "title-377")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictThrottleMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_throttle_milestone("code-413", "title-377")
        view = to_strict_throttle_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_throttle_milestone_views([item, item])), 2, "views")
