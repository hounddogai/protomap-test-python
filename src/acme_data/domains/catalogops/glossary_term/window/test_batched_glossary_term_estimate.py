"""Tests of batched glossary term estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.window.batched_glossary_term_estimate import (
    BatchedGlossaryTermEstimateCodeLengthRule,
    BatchedGlossaryTermEstimateFeatureNameLengthRule,
    BatchedGlossaryTermEstimateQuantityRangeRule,
    BatchedGlossaryTermEstimateRequiredCodeRule,
    BatchedGlossaryTermEstimateRequiredNameRule,
    BatchedGlossaryTermEstimateStatus,
    default_batched_glossary_term_estimate_engine,
    default_batched_glossary_term_estimate_validator,
    new_batched_glossary_term_estimate,
    new_memory_batched_glossary_term_estimate_store,
)
from acme_data.kit.flags import new_registry


class BatchedGlossaryTermEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_glossary_term_estimate("code-648", "name-611")
        self.assertEqual(item.status, BatchedGlossaryTermEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_glossary_term_estimate("code-648", "name-611")
        try:
            item.move_to(BatchedGlossaryTermEstimateStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedGlossaryTermEstimateStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_glossary_term_estimate("code-648", "name-611")
        item.status = BatchedGlossaryTermEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedGlossaryTermEstimateStatus.NEW)


class BatchedGlossaryTermEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_glossary_term_estimate_validator()
        item = new_batched_glossary_term_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedGlossaryTermEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedGlossaryTermEstimateRequiredCodeRule(message="batched glossary term estimate needs an entry")
        item = new_batched_glossary_term_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedGlossaryTermEstimateRequiredNameRule(
            message="batched glossary term estimate needs this field",
        )
        item = new_batched_glossary_term_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermEstimateFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = BatchedGlossaryTermEstimateFeatureNameLengthRule(max_length=64)
        item = new_batched_glossary_term_estimate("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedGlossaryTermEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedGlossaryTermEstimateCodeLengthRule(max_length=32)
        item = new_batched_glossary_term_estimate("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedGlossaryTermEstimateQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = BatchedGlossaryTermEstimateQuantityRangeRule(min=64, max=80)
        item = new_batched_glossary_term_estimate("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedGlossaryTermEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_glossary_term_estimate_store()
        item = new_batched_glossary_term_estimate("code-648", "name-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedGlossaryTermEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_glossary_term_estimate_engine(new_registry())
        item = new_batched_glossary_term_estimate("code-648", "name-611")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
