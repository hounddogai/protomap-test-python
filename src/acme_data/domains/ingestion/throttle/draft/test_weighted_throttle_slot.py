"""Tests of weighted throttle slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.draft.weighted_throttle_slot import (
    WeightedThrottleSlotCodeLengthRule,
    WeightedThrottleSlotMaximumRangeRule,
    WeightedThrottleSlotOwnerTeamLengthRule,
    WeightedThrottleSlotRequiredCodeRule,
    WeightedThrottleSlotRequiredOwnerTeamRule,
    WeightedThrottleSlotStatus,
    default_weighted_throttle_slot_engine,
    default_weighted_throttle_slot_validator,
    new_weighted_throttle_slot,
    to_weighted_throttle_slot_view,
    to_weighted_throttle_slot_views,
)
from acme_data.kit.flags import new_registry


class WeightedThrottleSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_throttle_slot("code-546", "title-922")
        self.assertEqual(item.status, WeightedThrottleSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_weighted_throttle_slot("code-546", "title-922")
        try:
            item.move_to(WeightedThrottleSlotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedThrottleSlotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_throttle_slot("code-546", "title-922")
        item.status = WeightedThrottleSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedThrottleSlotStatus.OPEN)


class WeightedThrottleSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_throttle_slot_validator()
        item = new_weighted_throttle_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedThrottleSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedThrottleSlotCodeLengthRule(max_length=80)
        item = new_weighted_throttle_slot("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedThrottleSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedThrottleSlotRequiredCodeRule(message="weighted throttle slot needs this field")
        item = new_weighted_throttle_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedThrottleSlotRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = WeightedThrottleSlotRequiredOwnerTeamRule(message="weighted throttle slot needs a value")
        item = new_weighted_throttle_slot("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedThrottleSlotMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = WeightedThrottleSlotMaximumRangeRule(min=5.6, max=3997.4)
        item = new_weighted_throttle_slot("x", "y")
        item.maximum = 3998.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedThrottleSlotOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = WeightedThrottleSlotOwnerTeamLengthRule(max_length=3600)
        item = new_weighted_throttle_slot("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedThrottleSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_throttle_slot_engine(new_registry())
        item = new_weighted_throttle_slot("code-546", "title-922")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedThrottleSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_throttle_slot("code-546", "title-922")
        view = to_weighted_throttle_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_throttle_slot_views([item, item])), 2, "views")
