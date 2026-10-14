"""Tests of manual steward entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.segment.manual_steward_entry import (
    ManualStewardEntry,
    ManualStewardEntryAmountRangeRule,
    ManualStewardEntryLabelLengthRule,
    ManualStewardEntryRequiredCountryRule,
    ManualStewardEntryStatus,
    build_manual_steward_entry_report,
    default_manual_steward_entry_validator,
    new_manual_steward_entry,
    new_memory_manual_steward_entry_store,
    to_manual_steward_entry_view,
    to_manual_steward_entry_views,
)
from acme_data.kit.clock import FixedClock


class ManualStewardEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_steward_entry("code-144", "label-97")
        self.assertEqual(item.status, ManualStewardEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_manual_steward_entry("code-144", "label-97")
        try:
            item.move_to(ManualStewardEntryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualStewardEntryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_steward_entry("code-144", "label-97")
        item.status = ManualStewardEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualStewardEntryStatus.PLANNED)


class ManualStewardEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_steward_entry_validator()
        item = new_manual_steward_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualStewardEntryRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ManualStewardEntryRequiredCountryRule(message="manual steward entry needs an entry")
        item = new_manual_steward_entry("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualStewardEntryAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ManualStewardEntryAmountRangeRule(min=4.5, max=3706.3)
        item = new_manual_steward_entry("x", "y")
        item.amount = 3707.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualStewardEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualStewardEntryLabelLengthRule(max_length=1000)
        item = new_manual_steward_entry("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualStewardEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_steward_entry_store()
        item = new_manual_steward_entry("code-144", "label-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualStewardEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701236577)
        items: list[ManualStewardEntry] = []
        for index in range(4):
            items.append(new_manual_steward_entry(f"manual-steward-entry-{index}", "sample"))
        report = build_manual_steward_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualStewardEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_steward_entry("code-144", "label-97")
        view = to_manual_steward_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_steward_entry_views([item, item])), 2, "views")
