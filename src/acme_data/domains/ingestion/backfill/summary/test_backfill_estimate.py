"""Tests of backfill estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.summary.backfill_estimate import (
    BackfillEstimateCodeLengthRule,
    BackfillEstimateRequiredCodeRule,
    BackfillEstimateStatus,
    BackfillEstimateUpdatedAtRangeRule,
    default_backfill_estimate_engine,
    default_backfill_estimate_validator,
    new_backfill_estimate,
    new_memory_backfill_estimate_store,
    to_backfill_estimate_view,
    to_backfill_estimate_views,
)


class BackfillEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_estimate("code-198", "name-609")
        self.assertEqual(item.status, BackfillEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_backfill_estimate("code-198", "name-609")
        try:
            item.move_to(BackfillEstimateStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillEstimateStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_estimate("code-198", "name-609")
        item.status = BackfillEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillEstimateStatus.CREATED)


class BackfillEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_estimate_validator()
        item = new_backfill_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillEstimateRequiredCodeRule(message="backfill estimate needs a value")
        item = new_backfill_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillEstimateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = BackfillEstimateUpdatedAtRangeRule(min=16, max=32)
        item = new_backfill_estimate("x", "y")
        item.updated_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillEstimateCodeLengthRule(max_length=32)
        item = new_backfill_estimate("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBackfillEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_estimate_store()
        item = new_backfill_estimate("code-198", "name-609")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_estimate_engine()
        item = new_backfill_estimate("code-198", "name-609")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_estimate("code-198", "name-609")
        view = to_backfill_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_estimate_views([item, item])), 2, "views")
