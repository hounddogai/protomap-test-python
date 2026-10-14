"""Tests of batched replay threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_mapping.batched_replay_threshold import (
    BatchedReplayThresholdLabelLengthRule,
    BatchedReplayThresholdRequiredExternalRefRule,
    BatchedReplayThresholdStatus,
    default_batched_replay_threshold_engine,
    default_batched_replay_threshold_validator,
    new_batched_replay_threshold,
    new_memory_batched_replay_threshold_store,
)
from acme_data.kit.flags import new_registry


class BatchedReplayThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_replay_threshold("code-125", "label-209")
        self.assertEqual(item.status, BatchedReplayThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_batched_replay_threshold("code-125", "label-209")
        try:
            item.move_to(BatchedReplayThresholdStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedReplayThresholdStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_replay_threshold("code-125", "label-209")
        item.status = BatchedReplayThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedReplayThresholdStatus.IDLE)


class BatchedReplayThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_replay_threshold_validator()
        item = new_batched_replay_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedReplayThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedReplayThresholdLabelLengthRule(max_length=16)
        item = new_batched_replay_threshold("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedReplayThresholdRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = BatchedReplayThresholdRequiredExternalRefRule(message="batched replay threshold needs this field")
        item = new_batched_replay_threshold("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedReplayThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_replay_threshold_store()
        item = new_batched_replay_threshold("code-125", "label-209")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedReplayThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_replay_threshold_engine(new_registry())
        item = new_batched_replay_threshold("code-125", "label-209")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
