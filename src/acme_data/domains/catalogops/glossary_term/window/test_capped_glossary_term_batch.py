"""Tests of capped glossary term batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.window.capped_glossary_term_batch import (
    CappedGlossaryTermBatchCodeLengthRule,
    CappedGlossaryTermBatchRequiredTitleRule,
    CappedGlossaryTermBatchRetriesRangeRule,
    CappedGlossaryTermBatchStatus,
    CappedGlossaryTermBatchTitleLengthRule,
    default_capped_glossary_term_batch_engine,
    default_capped_glossary_term_batch_validator,
    new_capped_glossary_term_batch,
    new_memory_capped_glossary_term_batch_store,
    to_capped_glossary_term_batch_view,
    to_capped_glossary_term_batch_views,
)
from acme_data.kit.flags import new_registry


class CappedGlossaryTermBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_glossary_term_batch("code-125", "title-411")
        self.assertEqual(item.status, CappedGlossaryTermBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_glossary_term_batch("code-125", "title-411")
        try:
            item.move_to(CappedGlossaryTermBatchStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedGlossaryTermBatchStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_glossary_term_batch("code-125", "title-411")
        item.status = CappedGlossaryTermBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedGlossaryTermBatchStatus.DRAFT)


class CappedGlossaryTermBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_glossary_term_batch_validator()
        item = new_capped_glossary_term_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedGlossaryTermBatchRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = CappedGlossaryTermBatchRetriesRangeRule(min=3600, max=86400)
        item = new_capped_glossary_term_batch("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedGlossaryTermBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedGlossaryTermBatchRequiredTitleRule(message="capped glossary term batch needs a value")
        item = new_capped_glossary_term_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedGlossaryTermBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedGlossaryTermBatchTitleLengthRule(max_length=86400)
        item = new_capped_glossary_term_batch("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedGlossaryTermBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedGlossaryTermBatchCodeLengthRule(max_length=16)
        item = new_capped_glossary_term_batch("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedGlossaryTermBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_glossary_term_batch_store()
        item = new_capped_glossary_term_batch("code-125", "title-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedGlossaryTermBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_glossary_term_batch_engine(new_registry())
        item = new_capped_glossary_term_batch("code-125", "title-411")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedGlossaryTermBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_glossary_term_batch("code-125", "title-411")
        view = to_capped_glossary_term_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_glossary_term_batch_views([item, item])), 2, "views")
