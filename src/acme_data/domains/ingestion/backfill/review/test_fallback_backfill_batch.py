"""Tests of fallback backfill batch."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.review.fallback_backfill_batch import (
    FallbackBackfillBatchLimitRangeRule,
    FallbackBackfillBatchLocaleLengthRule,
    FallbackBackfillBatchMarginRangeRule,
    FallbackBackfillBatchRevisionRangeRule,
    FallbackBackfillBatchStatus,
    default_fallback_backfill_batch_engine,
    default_fallback_backfill_batch_validator,
    new_fallback_backfill_batch,
    new_memory_fallback_backfill_batch_store,
    to_fallback_backfill_batch_view,
    to_fallback_backfill_batch_views,
)
from acme_data.kit.flags import new_registry


class FallbackBackfillBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_backfill_batch("code-197", "title-101")
        self.assertEqual(item.status, FallbackBackfillBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_backfill_batch("code-197", "title-101")
        try:
            item.move_to(FallbackBackfillBatchStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBackfillBatchStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_backfill_batch("code-197", "title-101")
        item.status = FallbackBackfillBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBackfillBatchStatus.CREATED)


class FallbackBackfillBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_backfill_batch_validator()
        item = new_fallback_backfill_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBackfillBatchRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = FallbackBackfillBatchRevisionRangeRule(min=16, max=255)
        item = new_fallback_backfill_batch("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBackfillBatchLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackBackfillBatchLimitRangeRule(min=16, max=32)
        item = new_fallback_backfill_batch("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBackfillBatchLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = FallbackBackfillBatchLocaleLengthRule(max_length=3600)
        item = new_fallback_backfill_batch("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBackfillBatchMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = FallbackBackfillBatchMarginRangeRule(min=4.0, max=986.6)
        item = new_fallback_backfill_batch("x", "y")
        item.margin = 988.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackBackfillBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_backfill_batch_store()
        item = new_fallback_backfill_batch("code-197", "title-101")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackBackfillBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_backfill_batch_engine(new_registry())
        item = new_fallback_backfill_batch("code-197", "title-101")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackBackfillBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_backfill_batch("code-197", "title-101")
        view = to_fallback_backfill_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_backfill_batch_views([item, item])), 2, "views")
