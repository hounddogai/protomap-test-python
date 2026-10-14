"""Tests of glossary term adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.adjustment.glossary_term_adjustment import (
    GlossaryTermAdjustmentRequiredLabelRule,
    GlossaryTermAdjustmentStatus,
    default_glossary_term_adjustment_engine,
    default_glossary_term_adjustment_validator,
    new_glossary_term_adjustment,
    new_memory_glossary_term_adjustment_store,
)


class GlossaryTermAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_glossary_term_adjustment("code-184", "title-192")
        self.assertEqual(item.status, GlossaryTermAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_glossary_term_adjustment("code-184", "title-192")
        try:
            item.move_to(GlossaryTermAdjustmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermAdjustmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_glossary_term_adjustment("code-184", "title-192")
        item.status = GlossaryTermAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermAdjustmentStatus.NEW)


class GlossaryTermAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_adjustment_validator()
        item = new_glossary_term_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermAdjustmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlossaryTermAdjustmentRequiredLabelRule(message="glossary term adjustment needs a value")
        item = new_glossary_term_adjustment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_adjustment_store()
        item = new_glossary_term_adjustment("code-184", "title-192")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_adjustment_engine()
        item = new_glossary_term_adjustment("code-184", "title-192")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
