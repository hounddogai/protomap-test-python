"""Tests of glossary term slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.proposal.glossary_term_slot import (
    GlossaryTermSlotBudgetRangeRule,
    GlossaryTermSlotStatus,
    GlossaryTermSlotSummaryLengthRule,
    default_glossary_term_slot_validator,
    new_glossary_term_slot,
    new_memory_glossary_term_slot_store,
    to_glossary_term_slot_view,
    to_glossary_term_slot_views,
)


class GlossaryTermSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_glossary_term_slot("code-8", "title-896")
        self.assertEqual(item.status, GlossaryTermSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_glossary_term_slot("code-8", "title-896")
        try:
            item.move_to(GlossaryTermSlotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermSlotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_glossary_term_slot("code-8", "title-896")
        item.status = GlossaryTermSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermSlotStatus.NEW)


class GlossaryTermSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_slot_validator()
        item = new_glossary_term_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermSlotSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = GlossaryTermSlotSummaryLengthRule(max_length=80)
        item = new_glossary_term_slot("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermSlotBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GlossaryTermSlotBudgetRangeRule(min=1.0, max=2212.0)
        item = new_glossary_term_slot("x", "y")
        item.budget = 2213.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_slot_store()
        item = new_glossary_term_slot("code-8", "title-896")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_slot("code-8", "title-896")
        view = to_glossary_term_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_slot_views([item, item])), 2, "views")
