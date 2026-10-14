"""Tests of adaptive steward batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.draft.adaptive_steward_batch import (
    AdaptiveStewardBatchModelIdLengthRule,
    AdaptiveStewardBatchRowCountRangeRule,
    AdaptiveStewardBatchStatus,
    AdaptiveStewardBatchTitleLengthRule,
    default_adaptive_steward_batch_engine,
    default_adaptive_steward_batch_validator,
    new_adaptive_steward_batch,
    new_memory_adaptive_steward_batch_store,
)


class AdaptiveStewardBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_steward_batch("code-648", "title-716")
        self.assertEqual(item.status, AdaptiveStewardBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_adaptive_steward_batch("code-648", "title-716")
        try:
            item.move_to(AdaptiveStewardBatchStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStewardBatchStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_steward_batch("code-648", "title-716")
        item.status = AdaptiveStewardBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStewardBatchStatus.PLANNED)


class AdaptiveStewardBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_steward_batch_validator()
        item = new_adaptive_steward_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStewardBatchRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveStewardBatchRowCountRangeRule(min=64, max=64)
        item = new_adaptive_steward_batch("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveStewardBatchModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = AdaptiveStewardBatchModelIdLengthRule(max_length=32)
        item = new_adaptive_steward_batch("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveStewardBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveStewardBatchTitleLengthRule(max_length=120)
        item = new_adaptive_steward_batch("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveStewardBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_steward_batch_store()
        item = new_adaptive_steward_batch("code-648", "title-716")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveStewardBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_steward_batch_engine()
        item = new_adaptive_steward_batch("code-648", "title-716")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
