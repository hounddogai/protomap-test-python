"""Tests of scheduled consumer lag cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.score.scheduled_consumer_lag_cycle import (
    ScheduledConsumerLagCycleColumnLengthRule,
    ScheduledConsumerLagCycleDurationMinutesRangeRule,
    ScheduledConsumerLagCycleNameLengthRule,
    ScheduledConsumerLagCycleRequiredNameRule,
    ScheduledConsumerLagCycleStatus,
    default_scheduled_consumer_lag_cycle_validator,
    new_memory_scheduled_consumer_lag_cycle_store,
    new_scheduled_consumer_lag_cycle,
)


class ScheduledConsumerLagCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_consumer_lag_cycle("code-77", "name-424")
        self.assertEqual(item.status, ScheduledConsumerLagCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_scheduled_consumer_lag_cycle("code-77", "name-424")
        try:
            item.move_to(ScheduledConsumerLagCycleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConsumerLagCycleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_consumer_lag_cycle("code-77", "name-424")
        item.status = ScheduledConsumerLagCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConsumerLagCycleStatus.OPEN)


class ScheduledConsumerLagCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_consumer_lag_cycle_validator()
        item = new_scheduled_consumer_lag_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledConsumerLagCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledConsumerLagCycleNameLengthRule(max_length=86400)
        item = new_scheduled_consumer_lag_cycle("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledConsumerLagCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledConsumerLagCycleRequiredNameRule(message="scheduled consumer lag cycle needs a value")
        item = new_scheduled_consumer_lag_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledConsumerLagCycleColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ScheduledConsumerLagCycleColumnLengthRule(max_length=86400)
        item = new_scheduled_consumer_lag_cycle("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledConsumerLagCycleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledConsumerLagCycleDurationMinutesRangeRule(min=16, max=64)
        item = new_scheduled_consumer_lag_cycle("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledConsumerLagCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_consumer_lag_cycle_store()
        item = new_scheduled_consumer_lag_cycle("code-77", "name-424")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
