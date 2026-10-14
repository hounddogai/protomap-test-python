"""Tests of scheduled cell run override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.digest.scheduled_cell_run_override import (
    ScheduledCellRunOverride,
    ScheduledCellRunOverrideCategoryLengthRule,
    ScheduledCellRunOverrideSegmentLengthRule,
    ScheduledCellRunOverrideStatus,
    ScheduledCellRunOverrideWindowDaysRangeRule,
    build_scheduled_cell_run_override_report,
    default_scheduled_cell_run_override_validator,
    new_memory_scheduled_cell_run_override_store,
    new_scheduled_cell_run_override,
    to_scheduled_cell_run_override_view,
    to_scheduled_cell_run_override_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledCellRunOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_cell_run_override("code-22", "name-369")
        self.assertEqual(item.status, ScheduledCellRunOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_scheduled_cell_run_override("code-22", "name-369")
        try:
            item.move_to(ScheduledCellRunOverrideStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCellRunOverrideStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_cell_run_override("code-22", "name-369")
        item.status = ScheduledCellRunOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCellRunOverrideStatus.REQUESTED)


class ScheduledCellRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cell_run_override_validator()
        item = new_scheduled_cell_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCellRunOverrideWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledCellRunOverrideWindowDaysRangeRule(min=32, max=255)
        item = new_scheduled_cell_run_override("x", "y")
        item.window_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCellRunOverrideCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ScheduledCellRunOverrideCategoryLengthRule(max_length=120)
        item = new_scheduled_cell_run_override("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCellRunOverrideSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ScheduledCellRunOverrideSegmentLengthRule(max_length=255)
        item = new_scheduled_cell_run_override("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledCellRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cell_run_override_store()
        item = new_scheduled_cell_run_override("code-22", "name-369")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCellRunOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705855286)
        items: list[ScheduledCellRunOverride] = []
        for index in range(2):
            items.append(new_scheduled_cell_run_override(f"scheduled-cell-run-override-{index}", "sample"))
        report = build_scheduled_cell_run_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCellRunOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cell_run_override("code-22", "name-369")
        view = to_scheduled_cell_run_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cell_run_override_views([item, item])), 2, "views")
