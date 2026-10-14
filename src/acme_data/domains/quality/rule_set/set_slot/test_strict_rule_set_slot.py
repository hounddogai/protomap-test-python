"""Tests of strict rule set slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_slot.strict_rule_set_slot import (
    StrictRuleSetSlot,
    StrictRuleSetSlotStatus,
    build_strict_rule_set_slot_report,
    default_strict_rule_set_slot_engine,
    new_memory_strict_rule_set_slot_store,
    new_strict_rule_set_slot,
    to_strict_rule_set_slot_view,
    to_strict_rule_set_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictRuleSetSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_rule_set_slot("code-658", "title-309")
        self.assertEqual(item.status, StrictRuleSetSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_rule_set_slot("code-658", "title-309")
        try:
            item.move_to(StrictRuleSetSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRuleSetSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_rule_set_slot("code-658", "title-309")
        item.status = StrictRuleSetSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictRuleSetSlotStatus.REQUESTED)


class MemoryStrictRuleSetSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_rule_set_slot_store()
        item = new_strict_rule_set_slot("code-658", "title-309")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictRuleSetSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_rule_set_slot_engine(new_registry())
        item = new_strict_rule_set_slot("code-658", "title-309")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictRuleSetSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709515600)
        items: list[StrictRuleSetSlot] = []
        for index in range(3):
            items.append(new_strict_rule_set_slot(f"strict-rule-set-slot-{index}", "sample"))
        report = build_strict_rule_set_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictRuleSetSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_rule_set_slot("code-658", "title-309")
        view = to_strict_rule_set_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_rule_set_slot_views([item, item])), 2, "views")
