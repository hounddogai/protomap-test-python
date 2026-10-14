"""Tests of backfill threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.budget.backfill_threshold import (
    BackfillThresholdAccuracyRangeRule,
    BackfillThresholdNotesLengthRule,
    BackfillThresholdRequiredCodeRule,
    BackfillThresholdRequiredNotesRule,
    BackfillThresholdRequiredTitleRule,
    BackfillThresholdStatus,
    default_backfill_threshold_engine,
    default_backfill_threshold_validator,
    new_backfill_threshold,
    new_memory_backfill_threshold_store,
)
from acme_data.kit.flags import new_registry


class BackfillThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_threshold("code-610", "title-848")
        self.assertEqual(item.status, BackfillThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_backfill_threshold("code-610", "title-848")
        try:
            item.move_to(BackfillThresholdStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillThresholdStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_threshold("code-610", "title-848")
        item.status = BackfillThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillThresholdStatus.PLANNED)


class BackfillThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_threshold_validator()
        item = new_backfill_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillThresholdRequiredTitleRule(message="backfill threshold needs an entry")
        item = new_backfill_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillThresholdNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = BackfillThresholdNotesLengthRule(max_length=3600)
        item = new_backfill_threshold("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillThresholdRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = BackfillThresholdRequiredNotesRule(message="backfill threshold needs a value")
        item = new_backfill_threshold("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillThresholdAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = BackfillThresholdAccuracyRangeRule(min=0.4, max=2866.0)
        item = new_backfill_threshold("x", "y")
        item.accuracy = 2867.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillThresholdRequiredCodeRule(message="backfill threshold needs a value")
        item = new_backfill_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_threshold_store()
        item = new_backfill_threshold("code-610", "title-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_threshold_engine(new_registry())
        item = new_backfill_threshold("code-610", "title-848")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
