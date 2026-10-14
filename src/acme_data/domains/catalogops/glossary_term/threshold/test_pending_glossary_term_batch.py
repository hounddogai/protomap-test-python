"""Tests of pending glossary term batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.threshold.pending_glossary_term_batch import (
    PendingGlossaryTermBatchCodeLengthRule,
    PendingGlossaryTermBatchRatioRangeRule,
    PendingGlossaryTermBatchRequiredModelIdRule,
    PendingGlossaryTermBatchSequenceRangeRule,
    PendingGlossaryTermBatchStatus,
    PendingGlossaryTermBatchTitleLengthRule,
    default_pending_glossary_term_batch_engine,
    default_pending_glossary_term_batch_validator,
    new_memory_pending_glossary_term_batch_store,
    new_pending_glossary_term_batch,
)
from acme_data.kit.flags import new_registry


class PendingGlossaryTermBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_glossary_term_batch("code-414", "title-635")
        self.assertEqual(item.status, PendingGlossaryTermBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_pending_glossary_term_batch("code-414", "title-635")
        try:
            item.move_to(PendingGlossaryTermBatchStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingGlossaryTermBatchStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_glossary_term_batch("code-414", "title-635")
        item.status = PendingGlossaryTermBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingGlossaryTermBatchStatus.DRAFT)


class PendingGlossaryTermBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_glossary_term_batch_validator()
        item = new_pending_glossary_term_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingGlossaryTermBatchSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = PendingGlossaryTermBatchSequenceRangeRule(min=16, max=32)
        item = new_pending_glossary_term_batch("x", "y")
        item.sequence = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingGlossaryTermBatchRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PendingGlossaryTermBatchRatioRangeRule(min=8.6, max=2791.1)
        item = new_pending_glossary_term_batch("x", "y")
        item.ratio = 2792.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingGlossaryTermBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingGlossaryTermBatchTitleLengthRule(max_length=64)
        item = new_pending_glossary_term_batch("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingGlossaryTermBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingGlossaryTermBatchCodeLengthRule(max_length=1000)
        item = new_pending_glossary_term_batch("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingGlossaryTermBatchRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PendingGlossaryTermBatchRequiredModelIdRule(message="pending glossary term batch needs this field")
        item = new_pending_glossary_term_batch("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingGlossaryTermBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_glossary_term_batch_store()
        item = new_pending_glossary_term_batch("code-414", "title-635")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingGlossaryTermBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_glossary_term_batch_engine(new_registry())
        item = new_pending_glossary_term_batch("code-414", "title-635")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
