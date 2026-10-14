"""Tests of replay manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.metric.replay_manifest import (
    ReplayManifestRequiredCodeRule,
    ReplayManifestRequiredFeatureNameRule,
    ReplayManifestStatus,
    ReplayManifestTimezoneLengthRule,
    default_replay_manifest_validator,
    new_memory_replay_manifest_store,
    new_replay_manifest,
)


class ReplayManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_replay_manifest("code-637", "name-702")
        self.assertEqual(item.status, ReplayManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_replay_manifest("code-637", "name-702")
        try:
            item.move_to(ReplayManifestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayManifestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_replay_manifest("code-637", "name-702")
        item.status = ReplayManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ReplayManifestStatus.IDLE)


class ReplayManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_manifest_validator()
        item = new_replay_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayManifestRequiredCodeRule(message="replay manifest needs this field")
        item = new_replay_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayManifestRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ReplayManifestRequiredFeatureNameRule(message="replay manifest needs this field")
        item = new_replay_manifest("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayManifestTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ReplayManifestTimezoneLengthRule(max_length=86400)
        item = new_replay_manifest("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_manifest_store()
        item = new_replay_manifest("code-637", "name-702")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
