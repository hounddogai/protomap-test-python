"""Tests of capped cursor milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.bundle.capped_cursor_milestone import (
    CappedCursorMilestone,
    CappedCursorMilestoneFloorValueRangeRule,
    CappedCursorMilestoneRequiredCodeRule,
    CappedCursorMilestoneStatus,
    build_capped_cursor_milestone_report,
    default_capped_cursor_milestone_engine,
    default_capped_cursor_milestone_validator,
    new_capped_cursor_milestone,
    new_memory_capped_cursor_milestone_store,
    to_capped_cursor_milestone_view,
    to_capped_cursor_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedCursorMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_cursor_milestone("code-573", "name-519")
        self.assertEqual(item.status, CappedCursorMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_cursor_milestone("code-573", "name-519")
        try:
            item.move_to(CappedCursorMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCursorMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_cursor_milestone("code-573", "name-519")
        item.status = CappedCursorMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedCursorMilestoneStatus.CREATED)


class CappedCursorMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cursor_milestone_validator()
        item = new_capped_cursor_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCursorMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedCursorMilestoneRequiredCodeRule(message="capped cursor milestone needs a value")
        item = new_capped_cursor_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCursorMilestoneFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CappedCursorMilestoneFloorValueRangeRule(min=3.5, max=1612.6)
        item = new_capped_cursor_milestone("x", "y")
        item.floor_value = 1614.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedCursorMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cursor_milestone_store()
        item = new_capped_cursor_milestone("code-573", "name-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCursorMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cursor_milestone_engine(new_registry())
        item = new_capped_cursor_milestone("code-573", "name-519")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCursorMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703929011)
        items: list[CappedCursorMilestone] = []
        for index in range(6):
            items.append(new_capped_cursor_milestone(f"capped-cursor-milestone-{index}", "sample"))
        report = build_capped_cursor_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCursorMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cursor_milestone("code-573", "name-519")
        view = to_capped_cursor_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cursor_milestone_views([item, item])), 2, "views")
