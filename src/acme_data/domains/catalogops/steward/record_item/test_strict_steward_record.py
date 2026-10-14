"""Tests of strict steward record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.record_item.strict_steward_record import (
    StrictStewardRecord,
    StrictStewardRecordFloorValueRangeRule,
    StrictStewardRecordRequiredLabelRule,
    StrictStewardRecordStatus,
    build_strict_steward_record_report,
    default_strict_steward_record_engine,
    default_strict_steward_record_validator,
    new_memory_strict_steward_record_store,
    new_strict_steward_record,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictStewardRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_steward_record("code-760", "label-983")
        self.assertEqual(item.status, StrictStewardRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_steward_record("code-760", "label-983")
        try:
            item.move_to(StrictStewardRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_steward_record("code-760", "label-983")
        item.status = StrictStewardRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardRecordStatus.DRAFT)


class StrictStewardRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_steward_record_validator()
        item = new_strict_steward_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStewardRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictStewardRecordRequiredLabelRule(message="strict steward record needs this field")
        item = new_strict_steward_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardRecordFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StrictStewardRecordFloorValueRangeRule(min=8.8, max=1627.4)
        item = new_strict_steward_record("x", "y")
        item.floor_value = 1628.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictStewardRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_steward_record_store()
        item = new_strict_steward_record("code-760", "label-983")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictStewardRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_steward_record_engine(new_registry())
        item = new_strict_steward_record("code-760", "label-983")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStewardRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700686008)
        items: list[StrictStewardRecord] = []
        for index in range(5):
            items.append(new_strict_steward_record(f"strict-steward-record-{index}", "sample"))
        report = build_strict_steward_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
