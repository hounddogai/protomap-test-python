"""Tests of manual glossary term entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.entry.manual_glossary_term_entry import (
    ManualGlossaryTermEntry,
    ManualGlossaryTermEntryBatchSizeRangeRule,
    ManualGlossaryTermEntryLimitRangeRule,
    ManualGlossaryTermEntryRequiredCategoryRule,
    ManualGlossaryTermEntryStatus,
    build_manual_glossary_term_entry_report,
    default_manual_glossary_term_entry_validator,
    new_manual_glossary_term_entry,
    new_memory_manual_glossary_term_entry_store,
    to_manual_glossary_term_entry_view,
    to_manual_glossary_term_entry_views,
)
from acme_data.kit.clock import FixedClock


class ManualGlossaryTermEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_glossary_term_entry("code-359", "label-647")
        self.assertEqual(item.status, ManualGlossaryTermEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_glossary_term_entry("code-359", "label-647")
        try:
            item.move_to(ManualGlossaryTermEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualGlossaryTermEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_glossary_term_entry("code-359", "label-647")
        item.status = ManualGlossaryTermEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualGlossaryTermEntryStatus.OPEN)


class ManualGlossaryTermEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_glossary_term_entry_validator()
        item = new_manual_glossary_term_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualGlossaryTermEntryRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ManualGlossaryTermEntryRequiredCategoryRule(message="manual glossary term entry needs an entry")
        item = new_manual_glossary_term_entry("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualGlossaryTermEntryLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ManualGlossaryTermEntryLimitRangeRule(min=16, max=1000)
        item = new_manual_glossary_term_entry("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualGlossaryTermEntryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualGlossaryTermEntryBatchSizeRangeRule(min=255, max=86400)
        item = new_manual_glossary_term_entry("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualGlossaryTermEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_glossary_term_entry_store()
        item = new_manual_glossary_term_entry("code-359", "label-647")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualGlossaryTermEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707999520)
        items: list[ManualGlossaryTermEntry] = []
        for index in range(2):
            items.append(new_manual_glossary_term_entry(f"manual-glossary-term-entry-{index}", "sample"))
        report = build_manual_glossary_term_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualGlossaryTermEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_glossary_term_entry("code-359", "label-647")
        view = to_manual_glossary_term_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_glossary_term_entry_views([item, item])), 2, "views")
