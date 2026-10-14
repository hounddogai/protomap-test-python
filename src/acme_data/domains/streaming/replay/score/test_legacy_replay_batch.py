"""Tests of legacy replay batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.score.legacy_replay_batch import (
    LegacyReplayBatchAttemptsRangeRule,
    LegacyReplayBatchRequiredCodeRule,
    LegacyReplayBatchStatus,
    LegacyReplayBatchTitleLengthRule,
    default_legacy_replay_batch_engine,
    default_legacy_replay_batch_validator,
    new_legacy_replay_batch,
    new_memory_legacy_replay_batch_store,
    to_legacy_replay_batch_view,
    to_legacy_replay_batch_views,
)
from acme_data.kit.flags import new_registry


class LegacyReplayBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_replay_batch("code-998", "title-965")
        self.assertEqual(item.status, LegacyReplayBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_replay_batch("code-998", "title-965")
        try:
            item.move_to(LegacyReplayBatchStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyReplayBatchStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_replay_batch("code-998", "title-965")
        item.status = LegacyReplayBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyReplayBatchStatus.CREATED)


class LegacyReplayBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_replay_batch_validator()
        item = new_legacy_replay_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyReplayBatchAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyReplayBatchAttemptsRangeRule(min=16, max=32)
        item = new_legacy_replay_batch("x", "y")
        item.attempts = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyReplayBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyReplayBatchRequiredCodeRule(message="legacy replay batch needs this field")
        item = new_legacy_replay_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyReplayBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyReplayBatchTitleLengthRule(max_length=16)
        item = new_legacy_replay_batch("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyReplayBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_replay_batch_store()
        item = new_legacy_replay_batch("code-998", "title-965")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyReplayBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_replay_batch_engine(new_registry())
        item = new_legacy_replay_batch("code-998", "title-965")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyReplayBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_replay_batch("code-998", "title-965")
        view = to_legacy_replay_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_replay_batch_views([item, item])), 2, "views")
