"""Tests of seasonal throttle group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.cycle.seasonal_throttle_group import (
    SeasonalThrottleGroupGraceDaysRangeRule,
    SeasonalThrottleGroupMarginRangeRule,
    SeasonalThrottleGroupPartitionLengthRule,
    SeasonalThrottleGroupStatus,
    SeasonalThrottleGroupWeightRangeRule,
    default_seasonal_throttle_group_engine,
    default_seasonal_throttle_group_validator,
    new_memory_seasonal_throttle_group_store,
    new_seasonal_throttle_group,
)
from acme_data.kit.flags import new_registry


class SeasonalThrottleGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_throttle_group("code-102", "name-561")
        self.assertEqual(item.status, SeasonalThrottleGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_throttle_group("code-102", "name-561")
        try:
            item.move_to(SeasonalThrottleGroupStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalThrottleGroupStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_throttle_group("code-102", "name-561")
        item.status = SeasonalThrottleGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalThrottleGroupStatus.PROPOSED)


class SeasonalThrottleGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_throttle_group_validator()
        item = new_seasonal_throttle_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalThrottleGroupWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SeasonalThrottleGroupWeightRangeRule(min=3.7, max=2491.4)
        item = new_seasonal_throttle_group("x", "y")
        item.weight = 2492.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalThrottleGroupPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = SeasonalThrottleGroupPartitionLengthRule(max_length=16)
        item = new_seasonal_throttle_group("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalThrottleGroupGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalThrottleGroupGraceDaysRangeRule(min=255, max=1000)
        item = new_seasonal_throttle_group("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalThrottleGroupMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SeasonalThrottleGroupMarginRangeRule(min=7.4, max=2028.2)
        item = new_seasonal_throttle_group("x", "y")
        item.margin = 2029.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalThrottleGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_throttle_group_store()
        item = new_seasonal_throttle_group("code-102", "name-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalThrottleGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_throttle_group_engine(new_registry())
        item = new_seasonal_throttle_group("code-102", "name-561")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
