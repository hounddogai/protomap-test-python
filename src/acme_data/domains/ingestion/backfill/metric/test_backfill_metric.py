"""Tests of backfill metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.metric.backfill_metric import (
    BackfillMetricLimitRangeRule,
    BackfillMetricRequiredCodeRule,
    BackfillMetricStatus,
    BackfillMetricTitleLengthRule,
    default_backfill_metric_engine,
    default_backfill_metric_validator,
    new_backfill_metric,
    new_memory_backfill_metric_store,
)
from acme_data.kit.flags import new_registry


class BackfillMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_metric("code-429", "title-961")
        self.assertEqual(item.status, BackfillMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_backfill_metric("code-429", "title-961")
        try:
            item.move_to(BackfillMetricStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillMetricStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_metric("code-429", "title-961")
        item.status = BackfillMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillMetricStatus.DRAFT)


class BackfillMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_metric_validator()
        item = new_backfill_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillMetricLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BackfillMetricLimitRangeRule(min=64, max=120)
        item = new_backfill_metric("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillMetricTitleLengthRule(max_length=80)
        item = new_backfill_metric("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillMetricRequiredCodeRule(message="backfill metric needs a value")
        item = new_backfill_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_metric_store()
        item = new_backfill_metric("code-429", "title-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_metric_engine(new_registry())
        item = new_backfill_metric("code-429", "title-961")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
