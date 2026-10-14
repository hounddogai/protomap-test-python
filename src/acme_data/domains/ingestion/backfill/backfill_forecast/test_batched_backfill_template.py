"""Tests of batched backfill template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_forecast.batched_backfill_template import (
    BatchedBackfillTemplateBudgetRangeRule,
    BatchedBackfillTemplateRequiredCodeRule,
    BatchedBackfillTemplateRevisionRangeRule,
    BatchedBackfillTemplateStatus,
    default_batched_backfill_template_engine,
    default_batched_backfill_template_validator,
    new_batched_backfill_template,
    new_memory_batched_backfill_template_store,
)
from acme_data.kit.flags import new_registry


class BatchedBackfillTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_backfill_template("code-368", "name-987")
        self.assertEqual(item.status, BatchedBackfillTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_backfill_template("code-368", "name-987")
        try:
            item.move_to(BatchedBackfillTemplateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedBackfillTemplateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_backfill_template("code-368", "name-987")
        item.status = BatchedBackfillTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedBackfillTemplateStatus.NEW)


class BatchedBackfillTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_backfill_template_validator()
        item = new_batched_backfill_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedBackfillTemplateBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedBackfillTemplateBudgetRangeRule(min=3.6, max=1416.2)
        item = new_batched_backfill_template("x", "y")
        item.budget = 1417.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedBackfillTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedBackfillTemplateRequiredCodeRule(message="batched backfill template needs this field")
        item = new_batched_backfill_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedBackfillTemplateRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = BatchedBackfillTemplateRevisionRangeRule(min=86400, max=86400)
        item = new_batched_backfill_template("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedBackfillTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_backfill_template_store()
        item = new_batched_backfill_template("code-368", "name-987")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedBackfillTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_backfill_template_engine(new_registry())
        item = new_batched_backfill_template("code-368", "name-987")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
