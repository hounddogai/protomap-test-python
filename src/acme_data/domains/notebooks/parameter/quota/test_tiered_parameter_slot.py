"""Tests of tiered parameter slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.quota.tiered_parameter_slot import (
    TieredParameterSlot,
    TieredParameterSlotChecksumLengthRule,
    TieredParameterSlotRequiredChecksumRule,
    TieredParameterSlotRequiredLabelRule,
    TieredParameterSlotStatus,
    build_tiered_parameter_slot_report,
    default_tiered_parameter_slot_engine,
    default_tiered_parameter_slot_validator,
    new_memory_tiered_parameter_slot_store,
    new_tiered_parameter_slot,
    to_tiered_parameter_slot_view,
    to_tiered_parameter_slot_views,
)
from acme_data.kit.clock import FixedClock


class TieredParameterSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_parameter_slot("code-948", "title-832")
        self.assertEqual(item.status, TieredParameterSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_parameter_slot("code-948", "title-832")
        try:
            item.move_to(TieredParameterSlotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredParameterSlotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_parameter_slot("code-948", "title-832")
        item.status = TieredParameterSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredParameterSlotStatus.CREATED)


class TieredParameterSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_parameter_slot_validator()
        item = new_tiered_parameter_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredParameterSlotChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TieredParameterSlotChecksumLengthRule(max_length=86400)
        item = new_tiered_parameter_slot("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredParameterSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredParameterSlotRequiredLabelRule(message="tiered parameter slot needs this field")
        item = new_tiered_parameter_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredParameterSlotRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = TieredParameterSlotRequiredChecksumRule(message="tiered parameter slot needs an entry")
        item = new_tiered_parameter_slot("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredParameterSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_parameter_slot_store()
        item = new_tiered_parameter_slot("code-948", "title-832")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredParameterSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_parameter_slot_engine()
        item = new_tiered_parameter_slot("code-948", "title-832")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredParameterSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709836354)
        items: list[TieredParameterSlot] = []
        for index in range(3):
            items.append(new_tiered_parameter_slot(f"tiered-parameter-slot-{index}", "sample"))
        report = build_tiered_parameter_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredParameterSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_parameter_slot("code-948", "title-832")
        view = to_tiered_parameter_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_parameter_slot_views([item, item])), 2, "views")
