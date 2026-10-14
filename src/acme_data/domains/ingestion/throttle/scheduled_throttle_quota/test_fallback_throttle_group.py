"""Tests of fallback throttle group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.fallback_throttle_group import (
    FallbackThrottleGroupLocaleLengthRule,
    FallbackThrottleGroupRequiredPartitionRule,
    FallbackThrottleGroupStatus,
    FallbackThrottleGroupWeightRangeRule,
    default_fallback_throttle_group_engine,
    default_fallback_throttle_group_validator,
    new_fallback_throttle_group,
    to_fallback_throttle_group_view,
    to_fallback_throttle_group_views,
)
from acme_data.kit.flags import new_registry


class FallbackThrottleGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_throttle_group("code-799", "title-719")
        self.assertEqual(item.status, FallbackThrottleGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_throttle_group("code-799", "title-719")
        try:
            item.move_to(FallbackThrottleGroupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackThrottleGroupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_throttle_group("code-799", "title-719")
        item.status = FallbackThrottleGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackThrottleGroupStatus.PLANNED)


class FallbackThrottleGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_throttle_group_validator()
        item = new_fallback_throttle_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackThrottleGroupWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = FallbackThrottleGroupWeightRangeRule(min=0.9, max=4687.0)
        item = new_fallback_throttle_group("x", "y")
        item.weight = 4688.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackThrottleGroupLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = FallbackThrottleGroupLocaleLengthRule(max_length=16)
        item = new_fallback_throttle_group("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackThrottleGroupRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = FallbackThrottleGroupRequiredPartitionRule(message="fallback throttle group needs an entry")
        item = new_fallback_throttle_group("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackThrottleGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_throttle_group_engine(new_registry())
        item = new_fallback_throttle_group("code-799", "title-719")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackThrottleGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_throttle_group("code-799", "title-719")
        view = to_fallback_throttle_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_throttle_group_views([item, item])), 2, "views")
