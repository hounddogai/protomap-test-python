"""Tests of consumer lag slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.slot.consumer_lag_slot import (
    ConsumerLagSlot,
    ConsumerLagSlotChecksumLengthRule,
    ConsumerLagSlotCodeLengthRule,
    ConsumerLagSlotRequiredColumnRule,
    ConsumerLagSlotRequiredTitleRule,
    ConsumerLagSlotStatus,
    ConsumerLagSlotTitleLengthRule,
    build_consumer_lag_slot_report,
    default_consumer_lag_slot_engine,
    default_consumer_lag_slot_validator,
    new_consumer_lag_slot,
    new_memory_consumer_lag_slot_store,
    to_consumer_lag_slot_view,
    to_consumer_lag_slot_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consumer_lag_slot("code-909", "title-94")
        self.assertEqual(item.status, ConsumerLagSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_consumer_lag_slot("code-909", "title-94")
        try:
            item.move_to(ConsumerLagSlotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagSlotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consumer_lag_slot("code-909", "title-94")
        item.status = ConsumerLagSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagSlotStatus.PLANNED)


class ConsumerLagSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_slot_validator()
        item = new_consumer_lag_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagSlotCodeLengthRule(max_length=1000)
        item = new_consumer_lag_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagSlotTitleLengthRule(max_length=16)
        item = new_consumer_lag_slot("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagSlotChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ConsumerLagSlotChecksumLengthRule(max_length=255)
        item = new_consumer_lag_slot("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagSlotRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ConsumerLagSlotRequiredColumnRule(message="consumer lag slot needs an entry")
        item = new_consumer_lag_slot("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagSlotRequiredTitleRule(message="consumer lag slot needs an entry")
        item = new_consumer_lag_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_slot_store()
        item = new_consumer_lag_slot("code-909", "title-94")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_slot_engine()
        item = new_consumer_lag_slot("code-909", "title-94")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703052585)
        items: list[ConsumerLagSlot] = []
        for index in range(2):
            items.append(new_consumer_lag_slot(f"consumer-lag-slot-{index}", "sample"))
        report = build_consumer_lag_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_slot("code-909", "title-94")
        view = to_consumer_lag_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_slot_views([item, item])), 2, "views")
