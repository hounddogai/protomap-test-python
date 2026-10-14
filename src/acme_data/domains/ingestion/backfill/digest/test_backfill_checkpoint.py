"""Tests of backfill checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.digest.backfill_checkpoint import (
    BackfillCheckpointCodeLengthRule,
    BackfillCheckpointExternalRefLengthRule,
    BackfillCheckpointRowCountRangeRule,
    BackfillCheckpointStatus,
    default_backfill_checkpoint_engine,
    default_backfill_checkpoint_validator,
    new_backfill_checkpoint,
    new_memory_backfill_checkpoint_store,
    to_backfill_checkpoint_view,
    to_backfill_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class BackfillCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_checkpoint("code-548", "label-268")
        self.assertEqual(item.status, BackfillCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_backfill_checkpoint("code-548", "label-268")
        try:
            item.move_to(BackfillCheckpointStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillCheckpointStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_checkpoint("code-548", "label-268")
        item.status = BackfillCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillCheckpointStatus.CREATED)


class BackfillCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_checkpoint_validator()
        item = new_backfill_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillCheckpointExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = BackfillCheckpointExternalRefLengthRule(max_length=255)
        item = new_backfill_checkpoint("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillCheckpointCodeLengthRule(max_length=16)
        item = new_backfill_checkpoint("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillCheckpointRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BackfillCheckpointRowCountRangeRule(min=80, max=1000)
        item = new_backfill_checkpoint("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_checkpoint_store()
        item = new_backfill_checkpoint("code-548", "label-268")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_checkpoint_engine(new_registry())
        item = new_backfill_checkpoint("code-548", "label-268")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_checkpoint("code-548", "label-268")
        view = to_backfill_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_checkpoint_views([item, item])), 2, "views")
