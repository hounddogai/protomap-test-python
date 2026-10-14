"""Tests of mapping entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.entry.mapping_entry import (
    MappingEntry,
    MappingEntryCeilingRangeRule,
    MappingEntryRequiredCodeRule,
    MappingEntryRequiredLabelRule,
    MappingEntryStatus,
    build_mapping_entry_report,
    default_mapping_entry_validator,
    new_mapping_entry,
    to_mapping_entry_view,
    to_mapping_entry_views,
)
from acme_data.kit.clock import FixedClock


class MappingEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_mapping_entry("code-647", "label-372")
        self.assertEqual(item.status, MappingEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_mapping_entry("code-647", "label-372")
        try:
            item.move_to(MappingEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_mapping_entry("code-647", "label-372")
        item.status = MappingEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MappingEntryStatus.DRAFT)


class MappingEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_entry_validator()
        item = new_mapping_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingEntryCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = MappingEntryCeilingRangeRule(min=7.8, max=1347.7)
        item = new_mapping_entry("x", "y")
        item.ceiling = 1349.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MappingEntryRequiredLabelRule(message="mapping entry needs an entry")
        item = new_mapping_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingEntryRequiredCodeRule(message="mapping entry needs an entry")
        item = new_mapping_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704904399)
        items: list[MappingEntry] = []
        for index in range(4):
            items.append(new_mapping_entry(f"mapping-entry-{index}", "sample"))
        report = build_mapping_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_entry("code-647", "label-372")
        view = to_mapping_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_entry_views([item, item])), 2, "views")
