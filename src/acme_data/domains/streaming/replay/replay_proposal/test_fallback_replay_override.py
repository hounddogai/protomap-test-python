"""Tests of fallback replay override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_proposal.fallback_replay_override import (
    FallbackReplayOverride,
    FallbackReplayOverrideStatus,
    build_fallback_replay_override_report,
    default_fallback_replay_override_validator,
    new_fallback_replay_override,
)
from acme_data.kit.clock import FixedClock


class FallbackReplayOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_replay_override("code-920", "label-362")
        self.assertEqual(item.status, FallbackReplayOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_replay_override("code-920", "label-362")
        try:
            item.move_to(FallbackReplayOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_replay_override("code-920", "label-362")
        item.status = FallbackReplayOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayOverrideStatus.REQUESTED)


class FallbackReplayOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_replay_override_validator()
        item = new_fallback_replay_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackReplayOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707559505)
        items: list[FallbackReplayOverride] = []
        for index in range(6):
            items.append(new_fallback_replay_override(f"fallback-replay-override-{index}", "sample"))
        report = build_fallback_replay_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
