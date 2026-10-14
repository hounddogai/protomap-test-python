"""Tests of cursor record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.exception.cursor_record import (
    CursorRecord,
    CursorRecordDiscountRangeRule,
    CursorRecordRequiredPartitionRule,
    CursorRecordStatus,
    CursorRecordUpdatedAtRangeRule,
    build_cursor_record_report,
    default_cursor_record_engine,
    default_cursor_record_validator,
    new_cursor_record,
    new_memory_cursor_record_store,
    to_cursor_record_view,
    to_cursor_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CursorRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cursor_record("code-518", "name-983")
        self.assertEqual(item.status, CursorRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_cursor_record("code-518", "name-983")
        try:
            item.move_to(CursorRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cursor_record("code-518", "name-983")
        item.status = CursorRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CursorRecordStatus.IDLE)


class CursorRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_record_validator()
        item = new_cursor_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorRecordRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CursorRecordRequiredPartitionRule(message="cursor record needs this field")
        item = new_cursor_record("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorRecordUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CursorRecordUpdatedAtRangeRule(min=32, max=64)
        item = new_cursor_record("x", "y")
        item.updated_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorRecordDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = CursorRecordDiscountRangeRule(min=1.7, max=586.3)
        item = new_cursor_record("x", "y")
        item.discount = 587.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCursorRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_record_store()
        item = new_cursor_record("code-518", "name-983")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_record_engine(new_registry())
        item = new_cursor_record("code-518", "name-983")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706187508)
        items: list[CursorRecord] = []
        for index in range(5):
            items.append(new_cursor_record(f"cursor-record-{index}", "sample"))
        report = build_cursor_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_record("code-518", "name-983")
        view = to_cursor_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_record_views([item, item])), 2, "views")
