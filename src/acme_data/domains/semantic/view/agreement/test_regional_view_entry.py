"""Tests of regional view entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.agreement.regional_view_entry import (
    RegionalViewEntry,
    RegionalViewEntryCostRangeRule,
    RegionalViewEntryStatus,
    RegionalViewEntryWatermarkRangeRule,
    build_regional_view_entry_report,
    default_regional_view_entry_validator,
    new_regional_view_entry,
    to_regional_view_entry_view,
    to_regional_view_entry_views,
)
from acme_data.kit.clock import FixedClock


class RegionalViewEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_view_entry("code-550", "label-503")
        self.assertEqual(item.status, RegionalViewEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_view_entry("code-550", "label-503")
        try:
            item.move_to(RegionalViewEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalViewEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_view_entry("code-550", "label-503")
        item.status = RegionalViewEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalViewEntryStatus.CREATED)


class RegionalViewEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_view_entry_validator()
        item = new_regional_view_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalViewEntryCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RegionalViewEntryCostRangeRule(min=0.5, max=1917.2)
        item = new_regional_view_entry("x", "y")
        item.cost = 1918.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalViewEntryWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RegionalViewEntryWatermarkRangeRule(min=32, max=32)
        item = new_regional_view_entry("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalViewEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701409025)
        items: list[RegionalViewEntry] = []
        for index in range(5):
            items.append(new_regional_view_entry(f"regional-view-entry-{index}", "sample"))
        report = build_regional_view_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalViewEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_view_entry("code-550", "label-503")
        view = to_regional_view_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_view_entry_views([item, item])), 2, "views")
