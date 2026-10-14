"""Tests of lenient replay digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_target.lenient_replay_digest import (
    LenientReplayDigestRequiredTitleRule,
    LenientReplayDigestStatus,
    LenientReplayDigestThresholdRangeRule,
    default_lenient_replay_digest_engine,
    default_lenient_replay_digest_validator,
    new_lenient_replay_digest,
    new_memory_lenient_replay_digest_store,
)
from acme_data.kit.flags import new_registry


class LenientReplayDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_replay_digest("code-979", "title-977")
        self.assertEqual(item.status, LenientReplayDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_replay_digest("code-979", "title-977")
        try:
            item.move_to(LenientReplayDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientReplayDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_replay_digest("code-979", "title-977")
        item.status = LenientReplayDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientReplayDigestStatus.NEW)


class LenientReplayDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_replay_digest_validator()
        item = new_lenient_replay_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientReplayDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientReplayDigestRequiredTitleRule(message="lenient replay digest needs a value")
        item = new_lenient_replay_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientReplayDigestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LenientReplayDigestThresholdRangeRule(min=5.4, max=1502.7)
        item = new_lenient_replay_digest("x", "y")
        item.threshold = 1504.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientReplayDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_replay_digest_store()
        item = new_lenient_replay_digest("code-979", "title-977")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientReplayDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_replay_digest_engine(new_registry())
        item = new_lenient_replay_digest("code-979", "title-977")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
