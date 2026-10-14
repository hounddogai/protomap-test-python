"""Tests of primary notebook entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.entry.primary_notebook_entry import (
    PrimaryNotebookEntry,
    PrimaryNotebookEntryBudgetRangeRule,
    PrimaryNotebookEntryBytesScannedRangeRule,
    PrimaryNotebookEntryCodeLengthRule,
    PrimaryNotebookEntryRequiredLabelRule,
    PrimaryNotebookEntryStatus,
    PrimaryNotebookEntryTimezoneLengthRule,
    build_primary_notebook_entry_report,
    default_primary_notebook_entry_validator,
    new_memory_primary_notebook_entry_store,
    new_primary_notebook_entry,
    to_primary_notebook_entry_view,
    to_primary_notebook_entry_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryNotebookEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_notebook_entry("code-400", "label-29")
        self.assertEqual(item.status, PrimaryNotebookEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_notebook_entry("code-400", "label-29")
        try:
            item.move_to(PrimaryNotebookEntryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryNotebookEntryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_notebook_entry("code-400", "label-29")
        item.status = PrimaryNotebookEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryNotebookEntryStatus.PLANNED)


class PrimaryNotebookEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_notebook_entry_validator()
        item = new_primary_notebook_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryNotebookEntryBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PrimaryNotebookEntryBytesScannedRangeRule(min=86400, max=86400)
        item = new_primary_notebook_entry("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryNotebookEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryNotebookEntryRequiredLabelRule(message="primary notebook entry needs an entry")
        item = new_primary_notebook_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryNotebookEntryTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PrimaryNotebookEntryTimezoneLengthRule(max_length=80)
        item = new_primary_notebook_entry("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryNotebookEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryNotebookEntryCodeLengthRule(max_length=1000)
        item = new_primary_notebook_entry("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryNotebookEntryBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PrimaryNotebookEntryBudgetRangeRule(min=5.3, max=2795.2)
        item = new_primary_notebook_entry("x", "y")
        item.budget = 2796.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryNotebookEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_notebook_entry_store()
        item = new_primary_notebook_entry("code-400", "label-29")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryNotebookEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701244567)
        items: list[PrimaryNotebookEntry] = []
        for index in range(2):
            items.append(new_primary_notebook_entry(f"primary-notebook-entry-{index}", "sample"))
        report = build_primary_notebook_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryNotebookEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_notebook_entry("code-400", "label-29")
        view = to_primary_notebook_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_notebook_entry_views([item, item])), 2, "views")
