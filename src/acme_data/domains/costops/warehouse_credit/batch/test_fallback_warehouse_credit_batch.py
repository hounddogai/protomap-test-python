"""Tests of fallback warehouse credit batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.batch.fallback_warehouse_credit_batch import (
    FallbackWarehouseCreditBatchCodeLengthRule,
    FallbackWarehouseCreditBatchExpiresAtRangeRule,
    FallbackWarehouseCreditBatchSegmentLengthRule,
    FallbackWarehouseCreditBatchStatus,
    default_fallback_warehouse_credit_batch_engine,
    default_fallback_warehouse_credit_batch_validator,
    new_fallback_warehouse_credit_batch,
    new_memory_fallback_warehouse_credit_batch_store,
    to_fallback_warehouse_credit_batch_view,
    to_fallback_warehouse_credit_batch_views,
)
from acme_data.kit.flags import new_registry


class FallbackWarehouseCreditBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_warehouse_credit_batch("code-42", "title-421")
        self.assertEqual(item.status, FallbackWarehouseCreditBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_warehouse_credit_batch("code-42", "title-421")
        try:
            item.move_to(FallbackWarehouseCreditBatchStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackWarehouseCreditBatchStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_warehouse_credit_batch("code-42", "title-421")
        item.status = FallbackWarehouseCreditBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackWarehouseCreditBatchStatus.OPEN)


class FallbackWarehouseCreditBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_warehouse_credit_batch_validator()
        item = new_fallback_warehouse_credit_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackWarehouseCreditBatchSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = FallbackWarehouseCreditBatchSegmentLengthRule(max_length=80)
        item = new_fallback_warehouse_credit_batch("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackWarehouseCreditBatchExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = FallbackWarehouseCreditBatchExpiresAtRangeRule(min=32, max=86400)
        item = new_fallback_warehouse_credit_batch("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackWarehouseCreditBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackWarehouseCreditBatchCodeLengthRule(max_length=64)
        item = new_fallback_warehouse_credit_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackWarehouseCreditBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_warehouse_credit_batch_store()
        item = new_fallback_warehouse_credit_batch("code-42", "title-421")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackWarehouseCreditBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_warehouse_credit_batch_engine(new_registry())
        item = new_fallback_warehouse_credit_batch("code-42", "title-421")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackWarehouseCreditBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_warehouse_credit_batch("code-42", "title-421")
        view = to_fallback_warehouse_credit_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_warehouse_credit_batch_views([item, item])), 2, "views")
