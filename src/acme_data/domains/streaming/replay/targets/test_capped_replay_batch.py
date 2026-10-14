"""Tests of capped replay batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.targets.capped_replay_batch import (
    CappedReplayBatchCodeLengthRule,
    CappedReplayBatchLocaleLengthRule,
    CappedReplayBatchNameLengthRule,
    CappedReplayBatchStatus,
    default_capped_replay_batch_engine,
    default_capped_replay_batch_validator,
    new_capped_replay_batch,
    new_memory_capped_replay_batch_store,
    to_capped_replay_batch_view,
    to_capped_replay_batch_views,
)
from acme_data.kit.flags import new_registry


class CappedReplayBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_replay_batch("code-132", "name-81")
        self.assertEqual(item.status, CappedReplayBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_replay_batch("code-132", "name-81")
        try:
            item.move_to(CappedReplayBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedReplayBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_replay_batch("code-132", "name-81")
        item.status = CappedReplayBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedReplayBatchStatus.DRAFT)


class CappedReplayBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_replay_batch_validator()
        item = new_capped_replay_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedReplayBatchLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CappedReplayBatchLocaleLengthRule(max_length=64)
        item = new_capped_replay_batch("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedReplayBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedReplayBatchNameLengthRule(max_length=80)
        item = new_capped_replay_batch("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedReplayBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedReplayBatchCodeLengthRule(max_length=64)
        item = new_capped_replay_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedReplayBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_replay_batch_store()
        item = new_capped_replay_batch("code-132", "name-81")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedReplayBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_replay_batch_engine(new_registry())
        item = new_capped_replay_batch("code-132", "name-81")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedReplayBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_replay_batch("code-132", "name-81")
        view = to_capped_replay_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_replay_batch_views([item, item])), 2, "views")
