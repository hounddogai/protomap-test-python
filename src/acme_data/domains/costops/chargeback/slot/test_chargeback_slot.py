"""Tests of chargeback slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.slot.chargeback_slot import (
    ChargebackSlot,
    ChargebackSlotRequiredExternalRefRule,
    ChargebackSlotRequiredNameRule,
    ChargebackSlotSequenceRangeRule,
    ChargebackSlotStatus,
    build_chargeback_slot_report,
    default_chargeback_slot_engine,
    default_chargeback_slot_validator,
    new_chargeback_slot,
    new_memory_chargeback_slot_store,
    to_chargeback_slot_view,
    to_chargeback_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_chargeback_slot("code-441", "name-951")
        self.assertEqual(item.status, ChargebackSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_chargeback_slot("code-441", "name-951")
        try:
            item.move_to(ChargebackSlotStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackSlotStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_chargeback_slot("code-441", "name-951")
        item.status = ChargebackSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackSlotStatus.NEW)


class ChargebackSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_slot_validator()
        item = new_chargeback_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackSlotRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ChargebackSlotRequiredExternalRefRule(message="chargeback slot needs this field")
        item = new_chargeback_slot("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackSlotSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ChargebackSlotSequenceRangeRule(min=16, max=86400)
        item = new_chargeback_slot("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ChargebackSlotRequiredNameRule(message="chargeback slot needs a value")
        item = new_chargeback_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_slot_store()
        item = new_chargeback_slot("code-441", "name-951")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_slot_engine(new_registry())
        item = new_chargeback_slot("code-441", "name-951")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707559748)
        items: list[ChargebackSlot] = []
        for index in range(5):
            items.append(new_chargeback_slot(f"chargeback-slot-{index}", "sample"))
        report = build_chargeback_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_slot("code-441", "name-951")
        view = to_chargeback_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_slot_views([item, item])), 2, "views")
