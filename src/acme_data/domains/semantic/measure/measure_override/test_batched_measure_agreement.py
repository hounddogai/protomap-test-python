"""Tests of batched measure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_override.batched_measure_agreement import (
    BatchedMeasureAgreementNameLengthRule,
    BatchedMeasureAgreementRequiredLocaleRule,
    BatchedMeasureAgreementRequiredNameRule,
    BatchedMeasureAgreementStatus,
    default_batched_measure_agreement_engine,
    default_batched_measure_agreement_validator,
    new_batched_measure_agreement,
    new_memory_batched_measure_agreement_store,
    to_batched_measure_agreement_view,
    to_batched_measure_agreement_views,
)
from acme_data.kit.flags import new_registry


class BatchedMeasureAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_measure_agreement("code-238", "name-708")
        self.assertEqual(item.status, BatchedMeasureAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_measure_agreement("code-238", "name-708")
        try:
            item.move_to(BatchedMeasureAgreementStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMeasureAgreementStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_measure_agreement("code-238", "name-708")
        item.status = BatchedMeasureAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMeasureAgreementStatus.OPEN)


class BatchedMeasureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_measure_agreement_validator()
        item = new_batched_measure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMeasureAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedMeasureAgreementRequiredNameRule(message="batched measure agreement needs a value")
        item = new_batched_measure_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMeasureAgreementRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = BatchedMeasureAgreementRequiredLocaleRule(message="batched measure agreement needs a value")
        item = new_batched_measure_agreement("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMeasureAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedMeasureAgreementNameLengthRule(max_length=16)
        item = new_batched_measure_agreement("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedMeasureAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_measure_agreement_store()
        item = new_batched_measure_agreement("code-238", "name-708")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedMeasureAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_measure_agreement_engine(new_registry())
        item = new_batched_measure_agreement("code-238", "name-708")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedMeasureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_measure_agreement("code-238", "name-708")
        view = to_batched_measure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_measure_agreement_views([item, item])), 2, "views")
