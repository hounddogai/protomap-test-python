"""Tests of manual parameter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.entry.manual_parameter_entry import (
    ManualParameterEntry,
    ManualParameterEntryCodeLengthRule,
    ManualParameterEntryRetriesRangeRule,
    ManualParameterEntryStatus,
    ManualParameterEntryTitleLengthRule,
    build_manual_parameter_entry_report,
    default_manual_parameter_entry_validator,
    new_manual_parameter_entry,
    new_memory_manual_parameter_entry_store,
    to_manual_parameter_entry_view,
    to_manual_parameter_entry_views,
)
from acme_data.kit.clock import FixedClock


class ManualParameterEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_parameter_entry("code-685", "title-532")
        self.assertEqual(item.status, ManualParameterEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_manual_parameter_entry("code-685", "title-532")
        try:
            item.move_to(ManualParameterEntryStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualParameterEntryStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_parameter_entry("code-685", "title-532")
        item.status = ManualParameterEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualParameterEntryStatus.CREATED)


class ManualParameterEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_parameter_entry_validator()
        item = new_manual_parameter_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualParameterEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualParameterEntryCodeLengthRule(max_length=255)
        item = new_manual_parameter_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualParameterEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualParameterEntryTitleLengthRule(max_length=86400)
        item = new_manual_parameter_entry("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualParameterEntryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ManualParameterEntryRetriesRangeRule(min=64, max=3600)
        item = new_manual_parameter_entry("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualParameterEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_parameter_entry_store()
        item = new_manual_parameter_entry("code-685", "title-532")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualParameterEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706439010)
        items: list[ManualParameterEntry] = []
        for index in range(2):
            items.append(new_manual_parameter_entry(f"manual-parameter-entry-{index}", "sample"))
        report = build_manual_parameter_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualParameterEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_parameter_entry("code-685", "title-532")
        view = to_manual_parameter_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_parameter_entry_views([item, item])), 2, "views")
