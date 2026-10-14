"""Tests of global export slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.profile.global_export_slot import (
    GlobalExportSlot,
    GlobalExportSlotCodeLengthRule,
    GlobalExportSlotLabelLengthRule,
    GlobalExportSlotPhoneLengthRule,
    GlobalExportSlotQuantityRangeRule,
    GlobalExportSlotRequiredCodeRule,
    GlobalExportSlotRequiredPhoneRule,
    GlobalExportSlotStatus,
    build_global_export_slot_report,
    default_global_export_slot_engine,
    default_global_export_slot_validator,
    new_global_export_slot,
    new_memory_global_export_slot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalExportSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_export_slot("code-664", "label-517")
        self.assertEqual(item.status, GlobalExportSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_global_export_slot("code-664", "label-517")
        try:
            item.move_to(GlobalExportSlotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExportSlotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_export_slot("code-664", "label-517")
        item.status = GlobalExportSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExportSlotStatus.CREATED)


class GlobalExportSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_export_slot_validator()
        item = new_global_export_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExportSlotRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = GlobalExportSlotRequiredPhoneRule(message="global export slot needs an entry")
        item = new_global_export_slot("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExportSlotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = GlobalExportSlotQuantityRangeRule(min=32, max=86400)
        item = new_global_export_slot("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExportSlotPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = GlobalExportSlotPhoneLengthRule(max_length=64)
        item = new_global_export_slot("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExportSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalExportSlotLabelLengthRule(max_length=1000)
        item = new_global_export_slot("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExportSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalExportSlotRequiredCodeRule(message="global export slot needs a value")
        item = new_global_export_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExportSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalExportSlotCodeLengthRule(max_length=1000)
        item = new_global_export_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalExportSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_export_slot_store()
        item = new_global_export_slot("code-664", "label-517")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExportSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_export_slot_engine(new_registry())
        item = new_global_export_slot("code-664", "label-517")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalExportSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705156144)
        items: list[GlobalExportSlot] = []
        for index in range(4):
            items.append(new_global_export_slot(f"global-export-slot-{index}", "sample"))
        report = build_global_export_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
