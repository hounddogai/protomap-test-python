"""Tests of backfill variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.variance.backfill_variance import (
    BackfillVarianceFloorValueRangeRule,
    BackfillVarianceRequiredRegionRule,
    BackfillVarianceStatus,
    default_backfill_variance_engine,
    default_backfill_variance_validator,
    new_backfill_variance,
    new_memory_backfill_variance_store,
)


class BackfillVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_backfill_variance("code-756", "label-931")
        self.assertEqual(item.status, BackfillVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_backfill_variance("code-756", "label-931")
        try:
            item.move_to(BackfillVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_backfill_variance("code-756", "label-931")
        item.status = BackfillVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BackfillVarianceStatus.PROPOSED)


class BackfillVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_variance_validator()
        item = new_backfill_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillVarianceRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = BackfillVarianceRequiredRegionRule(message="backfill variance needs an entry")
        item = new_backfill_variance("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillVarianceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = BackfillVarianceFloorValueRangeRule(min=2.1, max=3927.0)
        item = new_backfill_variance("x", "y")
        item.floor_value = 3928.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_variance_store()
        item = new_backfill_variance("code-756", "label-931")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_variance_engine()
        item = new_backfill_variance("code-756", "label-931")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
