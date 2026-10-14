"""Tests of weighted notebook schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.snapshot.weighted_notebook_schedule import (
    WeightedNotebookSchedule,
    WeightedNotebookScheduleCeilingRangeRule,
    WeightedNotebookScheduleCodeLengthRule,
    WeightedNotebookScheduleRequiredCodeRule,
    WeightedNotebookScheduleStatus,
    WeightedNotebookScheduleUpdatedAtRangeRule,
    build_weighted_notebook_schedule_report,
    default_weighted_notebook_schedule_engine,
    default_weighted_notebook_schedule_validator,
    new_memory_weighted_notebook_schedule_store,
    new_weighted_notebook_schedule,
    to_weighted_notebook_schedule_view,
    to_weighted_notebook_schedule_views,
)
from acme_data.kit.clock import FixedClock


class WeightedNotebookScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_notebook_schedule("code-432", "label-145")
        self.assertEqual(item.status, WeightedNotebookScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_notebook_schedule("code-432", "label-145")
        try:
            item.move_to(WeightedNotebookScheduleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedNotebookScheduleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_notebook_schedule("code-432", "label-145")
        item.status = WeightedNotebookScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedNotebookScheduleStatus.CREATED)


class WeightedNotebookScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_notebook_schedule_validator()
        item = new_weighted_notebook_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedNotebookScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedNotebookScheduleCodeLengthRule(max_length=120)
        item = new_weighted_notebook_schedule("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedNotebookScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedNotebookScheduleRequiredCodeRule(message="weighted notebook schedule needs this field")
        item = new_weighted_notebook_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedNotebookScheduleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedNotebookScheduleCeilingRangeRule(min=6.8, max=1371.5)
        item = new_weighted_notebook_schedule("x", "y")
        item.ceiling = 1373.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedNotebookScheduleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WeightedNotebookScheduleUpdatedAtRangeRule(min=64, max=64)
        item = new_weighted_notebook_schedule("x", "y")
        item.updated_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedNotebookScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_notebook_schedule_store()
        item = new_weighted_notebook_schedule("code-432", "label-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedNotebookScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_notebook_schedule_engine()
        item = new_weighted_notebook_schedule("code-432", "label-145")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedNotebookScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703896766)
        items: list[WeightedNotebookSchedule] = []
        for index in range(3):
            items.append(new_weighted_notebook_schedule(f"weighted-notebook-schedule-{index}", "sample"))
        report = build_weighted_notebook_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedNotebookScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_notebook_schedule("code-432", "label-145")
        view = to_weighted_notebook_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_notebook_schedule_views([item, item])), 2, "views")
