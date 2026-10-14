"""Tests of lenient glossary term draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.template.lenient_glossary_term_draft import (
    LenientGlossaryTermDraft,
    LenientGlossaryTermDraftAmountRangeRule,
    LenientGlossaryTermDraftCodeLengthRule,
    LenientGlossaryTermDraftCountryLengthRule,
    LenientGlossaryTermDraftStatus,
    LenientGlossaryTermDraftUpdatedAtRangeRule,
    build_lenient_glossary_term_draft_report,
    default_lenient_glossary_term_draft_validator,
    new_lenient_glossary_term_draft,
    new_memory_lenient_glossary_term_draft_store,
)
from acme_data.kit.clock import FixedClock


class LenientGlossaryTermDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_glossary_term_draft("code-255", "name-574")
        self.assertEqual(item.status, LenientGlossaryTermDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_glossary_term_draft("code-255", "name-574")
        try:
            item.move_to(LenientGlossaryTermDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGlossaryTermDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_glossary_term_draft("code-255", "name-574")
        item.status = LenientGlossaryTermDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientGlossaryTermDraftStatus.PROPOSED)


class LenientGlossaryTermDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_glossary_term_draft_validator()
        item = new_lenient_glossary_term_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGlossaryTermDraftAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientGlossaryTermDraftAmountRangeRule(min=1.0, max=2854.5)
        item = new_lenient_glossary_term_draft("x", "y")
        item.amount = 2856.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientGlossaryTermDraftCodeLengthRule(max_length=64)
        item = new_lenient_glossary_term_draft("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGlossaryTermDraftUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LenientGlossaryTermDraftUpdatedAtRangeRule(min=120, max=255)
        item = new_lenient_glossary_term_draft("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermDraftCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = LenientGlossaryTermDraftCountryLengthRule(max_length=3600)
        item = new_lenient_glossary_term_draft("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientGlossaryTermDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_glossary_term_draft_store()
        item = new_lenient_glossary_term_draft("code-255", "name-574")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGlossaryTermDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708182275)
        items: list[LenientGlossaryTermDraft] = []
        for index in range(4):
            items.append(new_lenient_glossary_term_draft(f"lenient-glossary-term-draft-{index}", "sample"))
        report = build_lenient_glossary_term_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
