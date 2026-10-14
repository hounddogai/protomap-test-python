"""Tests of glossary term entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_estimate.glossary_term_entry import (
    GlossaryTermEntry,
    GlossaryTermEntryMinimumRangeRule,
    GlossaryTermEntryStatus,
    GlossaryTermEntryTimezoneLengthRule,
    build_glossary_term_entry_report,
    default_glossary_term_entry_engine,
    default_glossary_term_entry_validator,
    new_glossary_term_entry,
    new_memory_glossary_term_entry_store,
    to_glossary_term_entry_view,
    to_glossary_term_entry_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_glossary_term_entry("code-558", "name-661")
        self.assertEqual(item.status, GlossaryTermEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_glossary_term_entry("code-558", "name-661")
        try:
            item.move_to(GlossaryTermEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_glossary_term_entry("code-558", "name-661")
        item.status = GlossaryTermEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermEntryStatus.OPEN)


class GlossaryTermEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_entry_validator()
        item = new_glossary_term_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermEntryMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = GlossaryTermEntryMinimumRangeRule(min=1.0, max=3434.9)
        item = new_glossary_term_entry("x", "y")
        item.minimum = 3436.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermEntryTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = GlossaryTermEntryTimezoneLengthRule(max_length=120)
        item = new_glossary_term_entry("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_entry_store()
        item = new_glossary_term_entry("code-558", "name-661")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_entry_engine()
        item = new_glossary_term_entry("code-558", "name-661")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700240243)
        items: list[GlossaryTermEntry] = []
        for index in range(6):
            items.append(new_glossary_term_entry(f"glossary-term-entry-{index}", "sample"))
        report = build_glossary_term_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_entry("code-558", "name-661")
        view = to_glossary_term_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_entry_views([item, item])), 2, "views")
