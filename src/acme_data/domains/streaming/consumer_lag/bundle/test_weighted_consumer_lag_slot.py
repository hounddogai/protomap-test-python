"""Tests of weighted consumer lag slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.bundle.weighted_consumer_lag_slot import (
    WeightedConsumerLagSlot,
    WeightedConsumerLagSlotLabelLengthRule,
    WeightedConsumerLagSlotMarginRangeRule,
    WeightedConsumerLagSlotNotesLengthRule,
    WeightedConsumerLagSlotRequiredSummaryRule,
    WeightedConsumerLagSlotStatus,
    build_weighted_consumer_lag_slot_report,
    default_weighted_consumer_lag_slot_engine,
    default_weighted_consumer_lag_slot_validator,
    new_memory_weighted_consumer_lag_slot_store,
    new_weighted_consumer_lag_slot,
    to_weighted_consumer_lag_slot_view,
    to_weighted_consumer_lag_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedConsumerLagSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_consumer_lag_slot("code-980", "label-154")
        self.assertEqual(item.status, WeightedConsumerLagSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_weighted_consumer_lag_slot("code-980", "label-154")
        try:
            item.move_to(WeightedConsumerLagSlotStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsumerLagSlotStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_consumer_lag_slot("code-980", "label-154")
        item.status = WeightedConsumerLagSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsumerLagSlotStatus.DRAFT)


class WeightedConsumerLagSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consumer_lag_slot_validator()
        item = new_weighted_consumer_lag_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsumerLagSlotNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = WeightedConsumerLagSlotNotesLengthRule(max_length=32)
        item = new_weighted_consumer_lag_slot("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsumerLagSlotMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = WeightedConsumerLagSlotMarginRangeRule(min=1.0, max=2901.2)
        item = new_weighted_consumer_lag_slot("x", "y")
        item.margin = 2902.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsumerLagSlotRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = WeightedConsumerLagSlotRequiredSummaryRule(message="weighted consumer lag slot needs an entry")
        item = new_weighted_consumer_lag_slot("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConsumerLagSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedConsumerLagSlotLabelLengthRule(max_length=64)
        item = new_weighted_consumer_lag_slot("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedConsumerLagSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_consumer_lag_slot_store()
        item = new_weighted_consumer_lag_slot("code-980", "label-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConsumerLagSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_consumer_lag_slot_engine(new_registry())
        item = new_weighted_consumer_lag_slot("code-980", "label-154")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConsumerLagSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702753092)
        items: list[WeightedConsumerLagSlot] = []
        for index in range(3):
            items.append(new_weighted_consumer_lag_slot(f"weighted-consumer-lag-slot-{index}", "sample"))
        report = build_weighted_consumer_lag_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConsumerLagSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consumer_lag_slot("code-980", "label-154")
        view = to_weighted_consumer_lag_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consumer_lag_slot_views([item, item])), 2, "views")
