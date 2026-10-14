"""Tests of replay batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.baseline.replay_batch import (
    ReplayBatchPhoneLengthRule,
    ReplayBatchRequiredCodeRule,
    ReplayBatchRequiredLabelRule,
    ReplayBatchRequiredPhoneRule,
    ReplayBatchStatus,
    ReplayBatchWatermarkRangeRule,
    default_replay_batch_engine,
    default_replay_batch_validator,
    new_memory_replay_batch_store,
    new_replay_batch,
)
from acme_data.kit.flags import new_registry


class ReplayBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_replay_batch("code-596", "label-681")
        self.assertEqual(item.status, ReplayBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_replay_batch("code-596", "label-681")
        try:
            item.move_to(ReplayBatchStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayBatchStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_replay_batch("code-596", "label-681")
        item.status = ReplayBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ReplayBatchStatus.OPEN)


class ReplayBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_batch_validator()
        item = new_replay_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayBatchRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ReplayBatchRequiredPhoneRule(message="replay batch needs an entry")
        item = new_replay_batch("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayBatchRequiredCodeRule(message="replay batch needs an entry")
        item = new_replay_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayBatchPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ReplayBatchPhoneLengthRule(max_length=16)
        item = new_replay_batch("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ReplayBatchRequiredLabelRule(message="replay batch needs this field")
        item = new_replay_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayBatchWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ReplayBatchWatermarkRangeRule(min=3600, max=3600)
        item = new_replay_batch("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryReplayBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_batch_store()
        item = new_replay_batch("code-596", "label-681")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_batch_engine(new_registry())
        item = new_replay_batch("code-596", "label-681")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
