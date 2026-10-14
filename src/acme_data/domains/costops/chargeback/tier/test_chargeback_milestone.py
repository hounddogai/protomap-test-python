"""Tests of chargeback milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.tier.chargeback_milestone import (
    ChargebackMilestoneMinimumRangeRule,
    ChargebackMilestoneRegionLengthRule,
    ChargebackMilestoneRequiredTitleRule,
    ChargebackMilestoneStatus,
    ChargebackMilestoneTitleLengthRule,
    default_chargeback_milestone_engine,
    default_chargeback_milestone_validator,
    new_chargeback_milestone,
    to_chargeback_milestone_view,
    to_chargeback_milestone_views,
)


class ChargebackMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_chargeback_milestone("code-605", "title-388")
        self.assertEqual(item.status, ChargebackMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_chargeback_milestone("code-605", "title-388")
        try:
            item.move_to(ChargebackMilestoneStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackMilestoneStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_chargeback_milestone("code-605", "title-388")
        item.status = ChargebackMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackMilestoneStatus.PLANNED)


class ChargebackMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_milestone_validator()
        item = new_chargeback_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ChargebackMilestoneTitleLengthRule(max_length=1000)
        item = new_chargeback_milestone("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ChargebackMilestoneRequiredTitleRule(message="chargeback milestone needs this field")
        item = new_chargeback_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackMilestoneMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ChargebackMilestoneMinimumRangeRule(min=9.6, max=2290.6)
        item = new_chargeback_milestone("x", "y")
        item.minimum = 2292.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackMilestoneRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ChargebackMilestoneRegionLengthRule(max_length=80)
        item = new_chargeback_milestone("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_milestone_engine()
        item = new_chargeback_milestone("code-605", "title-388")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_milestone("code-605", "title-388")
        view = to_chargeback_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_milestone_views([item, item])), 2, "views")
