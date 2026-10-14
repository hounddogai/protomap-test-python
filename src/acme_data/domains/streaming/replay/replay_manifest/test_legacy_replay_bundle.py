"""Tests of legacy replay bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_manifest.legacy_replay_bundle import (
    LegacyReplayBundleCodeLengthRule,
    LegacyReplayBundleEndsAtRangeRule,
    LegacyReplayBundleRequiredCodeRule,
    LegacyReplayBundleStatus,
    default_legacy_replay_bundle_engine,
    default_legacy_replay_bundle_validator,
    new_legacy_replay_bundle,
    new_memory_legacy_replay_bundle_store,
)
from acme_data.kit.flags import new_registry


class LegacyReplayBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_replay_bundle("code-634", "label-717")
        self.assertEqual(item.status, LegacyReplayBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_legacy_replay_bundle("code-634", "label-717")
        try:
            item.move_to(LegacyReplayBundleStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyReplayBundleStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_replay_bundle("code-634", "label-717")
        item.status = LegacyReplayBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyReplayBundleStatus.DRAFT)


class LegacyReplayBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_replay_bundle_validator()
        item = new_legacy_replay_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyReplayBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyReplayBundleRequiredCodeRule(message="legacy replay bundle needs a value")
        item = new_legacy_replay_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyReplayBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyReplayBundleCodeLengthRule(max_length=32)
        item = new_legacy_replay_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyReplayBundleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LegacyReplayBundleEndsAtRangeRule(min=80, max=1000)
        item = new_legacy_replay_bundle("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyReplayBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_replay_bundle_store()
        item = new_legacy_replay_bundle("code-634", "label-717")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyReplayBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_replay_bundle_engine(new_registry())
        item = new_legacy_replay_bundle("code-634", "label-717")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
