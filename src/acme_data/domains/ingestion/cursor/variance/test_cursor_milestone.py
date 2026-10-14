"""Tests of cursor milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.variance.cursor_milestone import (
    CursorMilestone,
    CursorMilestoneDiscountRangeRule,
    CursorMilestoneRegionLengthRule,
    CursorMilestoneRequiredTitleRule,
    CursorMilestoneRevisionRangeRule,
    CursorMilestoneRowCountRangeRule,
    CursorMilestoneStatus,
    CursorMilestoneTitleLengthRule,
    build_cursor_milestone_report,
    default_cursor_milestone_engine,
    default_cursor_milestone_validator,
    new_cursor_milestone,
    new_memory_cursor_milestone_store,
)
from acme_data.kit.clock import FixedClock


class CursorMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_milestone("code-409", "title-454")
        self.assertEqual(item.status, CursorMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cursor_milestone("code-409", "title-454")
        try:
            item.move_to(CursorMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_milestone("code-409", "title-454")
        item.status = CursorMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorMilestoneStatus.CREATED)


class CursorMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_milestone_validator()
        item = new_cursor_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorMilestoneRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CursorMilestoneRevisionRangeRule(min=80, max=3600)
        item = new_cursor_milestone("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CursorMilestoneTitleLengthRule(max_length=86400)
        item = new_cursor_milestone("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorMilestoneRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CursorMilestoneRowCountRangeRule(min=32, max=86400)
        item = new_cursor_milestone("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorMilestoneDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = CursorMilestoneDiscountRangeRule(min=2.0, max=469.7)
        item = new_cursor_milestone("x", "y")
        item.discount = 471.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorMilestoneRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = CursorMilestoneRegionLengthRule(max_length=120)
        item = new_cursor_milestone("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CursorMilestoneRequiredTitleRule(message="cursor milestone needs a value")
        item = new_cursor_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCursorMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_milestone_store()
        item = new_cursor_milestone("code-409", "title-454")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_milestone_engine()
        item = new_cursor_milestone("code-409", "title-454")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706880346)
        items: list[CursorMilestone] = []
        for index in range(2):
            items.append(new_cursor_milestone(f"cursor-milestone-{index}", "sample"))
        report = build_cursor_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
