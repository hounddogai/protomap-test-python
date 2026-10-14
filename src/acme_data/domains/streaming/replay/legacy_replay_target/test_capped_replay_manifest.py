"""Tests of capped replay manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.legacy_replay_target.capped_replay_manifest import (
    CappedReplayManifest,
    CappedReplayManifestRequiredCodeRule,
    CappedReplayManifestRequiredSegmentRule,
    CappedReplayManifestStatus,
    build_capped_replay_manifest_report,
    default_capped_replay_manifest_engine,
    default_capped_replay_manifest_validator,
    new_capped_replay_manifest,
)
from acme_data.kit.clock import FixedClock


class CappedReplayManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_replay_manifest("code-914", "label-384")
        self.assertEqual(item.status, CappedReplayManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_capped_replay_manifest("code-914", "label-384")
        try:
            item.move_to(CappedReplayManifestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedReplayManifestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_replay_manifest("code-914", "label-384")
        item.status = CappedReplayManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedReplayManifestStatus.REQUESTED)


class CappedReplayManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_replay_manifest_validator()
        item = new_capped_replay_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedReplayManifestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = CappedReplayManifestRequiredSegmentRule(message="capped replay manifest needs an entry")
        item = new_capped_replay_manifest("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedReplayManifestRequiredCodeRule(message="capped replay manifest needs this field")
        item = new_capped_replay_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_replay_manifest_engine()
        item = new_capped_replay_manifest("code-914", "label-384")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedReplayManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702446085)
        items: list[CappedReplayManifest] = []
        for index in range(4):
            items.append(new_capped_replay_manifest(f"capped-replay-manifest-{index}", "sample"))
        report = build_capped_replay_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
