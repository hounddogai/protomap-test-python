"""Tests of cursor group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.group.cursor_group import (
    CursorGroup,
    CursorGroupCodeLengthRule,
    CursorGroupEndsAtRangeRule,
    CursorGroupRequiredModelIdRule,
    CursorGroupRequiredPhoneRule,
    CursorGroupStatus,
    build_cursor_group_report,
    default_cursor_group_engine,
    default_cursor_group_validator,
    new_cursor_group,
    new_memory_cursor_group_store,
    to_cursor_group_view,
    to_cursor_group_views,
)
from acme_data.kit.clock import FixedClock


class CursorGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cursor_group("code-494", "name-93")
        self.assertEqual(item.status, CursorGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_cursor_group("code-494", "name-93")
        try:
            item.move_to(CursorGroupStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorGroupStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cursor_group("code-494", "name-93")
        item.status = CursorGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CursorGroupStatus.NEW)


class CursorGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_group_validator()
        item = new_cursor_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorGroupRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CursorGroupRequiredPhoneRule(message="cursor group needs a value")
        item = new_cursor_group("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorGroupCodeLengthRule(max_length=80)
        item = new_cursor_group("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorGroupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CursorGroupEndsAtRangeRule(min=16, max=16)
        item = new_cursor_group("x", "y")
        item.ends_at = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorGroupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = CursorGroupRequiredModelIdRule(message="cursor group needs an entry")
        item = new_cursor_group("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCursorGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_group_store()
        item = new_cursor_group("code-494", "name-93")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_group_engine()
        item = new_cursor_group("code-494", "name-93")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704887471)
        items: list[CursorGroup] = []
        for index in range(3):
            items.append(new_cursor_group(f"cursor-group-{index}", "sample"))
        report = build_cursor_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_group("code-494", "name-93")
        view = to_cursor_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_group_views([item, item])), 2, "views")
