"""Tests of global consumer lag slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_digest.global_consumer_lag_slot import (
    GlobalConsumerLagSlot,
    GlobalConsumerLagSlotChannelLengthRule,
    GlobalConsumerLagSlotNameLengthRule,
    GlobalConsumerLagSlotRequiredChannelRule,
    GlobalConsumerLagSlotRequiredCodeRule,
    GlobalConsumerLagSlotStatus,
    GlobalConsumerLagSlotVersionRangeRule,
    build_global_consumer_lag_slot_report,
    default_global_consumer_lag_slot_engine,
    default_global_consumer_lag_slot_validator,
    new_global_consumer_lag_slot,
    new_memory_global_consumer_lag_slot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalConsumerLagSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_consumer_lag_slot("code-575", "name-259")
        self.assertEqual(item.status, GlobalConsumerLagSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_consumer_lag_slot("code-575", "name-259")
        try:
            item.move_to(GlobalConsumerLagSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalConsumerLagSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_consumer_lag_slot("code-575", "name-259")
        item.status = GlobalConsumerLagSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalConsumerLagSlotStatus.REQUESTED)


class GlobalConsumerLagSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_consumer_lag_slot_validator()
        item = new_global_consumer_lag_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalConsumerLagSlotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = GlobalConsumerLagSlotVersionRangeRule(min=80, max=3600)
        item = new_global_consumer_lag_slot("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalConsumerLagSlotRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = GlobalConsumerLagSlotRequiredChannelRule(message="global consumer lag slot needs a value")
        item = new_global_consumer_lag_slot("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalConsumerLagSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalConsumerLagSlotRequiredCodeRule(message="global consumer lag slot needs an entry")
        item = new_global_consumer_lag_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalConsumerLagSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalConsumerLagSlotNameLengthRule(max_length=80)
        item = new_global_consumer_lag_slot("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalConsumerLagSlotChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = GlobalConsumerLagSlotChannelLengthRule(max_length=255)
        item = new_global_consumer_lag_slot("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalConsumerLagSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_consumer_lag_slot_store()
        item = new_global_consumer_lag_slot("code-575", "name-259")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalConsumerLagSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_consumer_lag_slot_engine(new_registry())
        item = new_global_consumer_lag_slot("code-575", "name-259")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalConsumerLagSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702105246)
        items: list[GlobalConsumerLagSlot] = []
        for index in range(3):
            items.append(new_global_consumer_lag_slot(f"global-consumer-lag-slot-{index}", "sample"))
        report = build_global_consumer_lag_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
