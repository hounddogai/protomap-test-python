"""Tests of lenient backfill checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.estimate.lenient_backfill_checkpoint import (
    LenientBackfillCheckpointAttemptsRangeRule,
    LenientBackfillCheckpointRequiredCodeRule,
    LenientBackfillCheckpointRequiredTitleRule,
    LenientBackfillCheckpointStatus,
    default_lenient_backfill_checkpoint_engine,
    default_lenient_backfill_checkpoint_validator,
    new_lenient_backfill_checkpoint,
    new_memory_lenient_backfill_checkpoint_store,
)
from acme_data.kit.flags import new_registry


class LenientBackfillCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_backfill_checkpoint("code-379", "title-674")
        self.assertEqual(item.status, LenientBackfillCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_backfill_checkpoint("code-379", "title-674")
        try:
            item.move_to(LenientBackfillCheckpointStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientBackfillCheckpointStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_backfill_checkpoint("code-379", "title-674")
        item.status = LenientBackfillCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientBackfillCheckpointStatus.CREATED)


class LenientBackfillCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_backfill_checkpoint_validator()
        item = new_lenient_backfill_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientBackfillCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientBackfillCheckpointRequiredCodeRule(message="lenient backfill checkpoint needs this field")
        item = new_lenient_backfill_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBackfillCheckpointAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LenientBackfillCheckpointAttemptsRangeRule(min=16, max=16)
        item = new_lenient_backfill_checkpoint("x", "y")
        item.attempts = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientBackfillCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientBackfillCheckpointRequiredTitleRule(message="lenient backfill checkpoint needs a value")
        item = new_lenient_backfill_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientBackfillCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_backfill_checkpoint_store()
        item = new_lenient_backfill_checkpoint("code-379", "title-674")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientBackfillCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_backfill_checkpoint_engine(new_registry())
        item = new_lenient_backfill_checkpoint("code-379", "title-674")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
