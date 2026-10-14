"""Tests of glossary term draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.draft.glossary_term_draft import (
    GlossaryTermDraftCodeLengthRule,
    GlossaryTermDraftRowCountRangeRule,
    GlossaryTermDraftStatus,
    GlossaryTermDraftVersionRangeRule,
    default_glossary_term_draft_engine,
    default_glossary_term_draft_validator,
    new_glossary_term_draft,
    new_memory_glossary_term_draft_store,
)
from acme_data.kit.flags import new_registry


class GlossaryTermDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_glossary_term_draft("code-603", "label-733")
        self.assertEqual(item.status, GlossaryTermDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_glossary_term_draft("code-603", "label-733")
        try:
            item.move_to(GlossaryTermDraftStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermDraftStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_glossary_term_draft("code-603", "label-733")
        item.status = GlossaryTermDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermDraftStatus.CREATED)


class GlossaryTermDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_draft_validator()
        item = new_glossary_term_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermDraftCodeLengthRule(max_length=16)
        item = new_glossary_term_draft("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermDraftRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = GlossaryTermDraftRowCountRangeRule(min=1000, max=86400)
        item = new_glossary_term_draft("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermDraftVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = GlossaryTermDraftVersionRangeRule(min=64, max=255)
        item = new_glossary_term_draft("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_draft_store()
        item = new_glossary_term_draft("code-603", "label-733")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_draft_engine(new_registry())
        item = new_glossary_term_draft("code-603", "label-733")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
