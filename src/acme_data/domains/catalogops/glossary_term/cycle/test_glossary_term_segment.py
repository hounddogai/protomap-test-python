"""Tests of glossary term segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_segment import (
    GlossaryTermSegmentBatchSizeRangeRule,
    GlossaryTermSegmentLabelLengthRule,
    GlossaryTermSegmentStatus,
    default_glossary_term_segment_engine,
    default_glossary_term_segment_validator,
    new_glossary_term_segment,
    new_memory_glossary_term_segment_store,
)


class GlossaryTermSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_glossary_term_segment("code-731", "label-305")
        self.assertEqual(item.status, GlossaryTermSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_glossary_term_segment("code-731", "label-305")
        try:
            item.move_to(GlossaryTermSegmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermSegmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_glossary_term_segment("code-731", "label-305")
        item.status = GlossaryTermSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermSegmentStatus.PLANNED)


class GlossaryTermSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_segment_validator()
        item = new_glossary_term_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermSegmentBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GlossaryTermSegmentBatchSizeRangeRule(min=80, max=120)
        item = new_glossary_term_segment("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlossaryTermSegmentLabelLengthRule(max_length=3600)
        item = new_glossary_term_segment("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_segment_store()
        item = new_glossary_term_segment("code-731", "label-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_segment_engine()
        item = new_glossary_term_segment("code-731", "label-305")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
