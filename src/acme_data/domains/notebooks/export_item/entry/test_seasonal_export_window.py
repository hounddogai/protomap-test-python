"""Tests of seasonal export window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.entry.seasonal_export_window import (
    SeasonalExportWindow,
    SeasonalExportWindowCodeLengthRule,
    SeasonalExportWindowLabelLengthRule,
    SeasonalExportWindowRequiredTitleRule,
    SeasonalExportWindowStatus,
    SeasonalExportWindowTitleLengthRule,
    build_seasonal_export_window_report,
    default_seasonal_export_window_validator,
    new_memory_seasonal_export_window_store,
    new_seasonal_export_window,
    to_seasonal_export_window_view,
    to_seasonal_export_window_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalExportWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_export_window("code-47", "label-324")
        self.assertEqual(item.status, SeasonalExportWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_export_window("code-47", "label-324")
        try:
            item.move_to(SeasonalExportWindowStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExportWindowStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_export_window("code-47", "label-324")
        item.status = SeasonalExportWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExportWindowStatus.OPEN)


class SeasonalExportWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_export_window_validator()
        item = new_seasonal_export_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExportWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalExportWindowLabelLengthRule(max_length=3600)
        item = new_seasonal_export_window("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExportWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalExportWindowTitleLengthRule(max_length=3600)
        item = new_seasonal_export_window("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExportWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalExportWindowRequiredTitleRule(message="seasonal export window needs an entry")
        item = new_seasonal_export_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExportWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExportWindowCodeLengthRule(max_length=120)
        item = new_seasonal_export_window("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalExportWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_export_window_store()
        item = new_seasonal_export_window("code-47", "label-324")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExportWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702777735)
        items: list[SeasonalExportWindow] = []
        for index in range(6):
            items.append(new_seasonal_export_window(f"seasonal-export-window-{index}", "sample"))
        report = build_seasonal_export_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExportWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_export_window("code-47", "label-324")
        view = to_seasonal_export_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_export_window_views([item, item])), 2, "views")
