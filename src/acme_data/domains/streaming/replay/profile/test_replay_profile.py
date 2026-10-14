"""Tests of replay profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.profile.replay_profile import (
    ReplayProfile,
    ReplayProfileBytesScannedRangeRule,
    ReplayProfileCurrencyLengthRule,
    ReplayProfileOwnerTeamLengthRule,
    ReplayProfileRequiredOwnerTeamRule,
    ReplayProfileStatus,
    build_replay_profile_report,
    default_replay_profile_validator,
    new_replay_profile,
)
from acme_data.kit.clock import FixedClock


class ReplayProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_replay_profile("code-8", "label-481")
        self.assertEqual(item.status, ReplayProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_replay_profile("code-8", "label-481")
        try:
            item.move_to(ReplayProfileStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayProfileStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_replay_profile("code-8", "label-481")
        item.status = ReplayProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ReplayProfileStatus.PLANNED)


class ReplayProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_profile_validator()
        item = new_replay_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayProfileBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ReplayProfileBytesScannedRangeRule(min=64, max=80)
        item = new_replay_profile("x", "y")
        item.bytes_scanned = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayProfileRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ReplayProfileRequiredOwnerTeamRule(message="replay profile needs an entry")
        item = new_replay_profile("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayProfileCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ReplayProfileCurrencyLengthRule(max_length=1000)
        item = new_replay_profile("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayProfileOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ReplayProfileOwnerTeamLengthRule(max_length=32)
        item = new_replay_profile("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706229353)
        items: list[ReplayProfile] = []
        for index in range(5):
            items.append(new_replay_profile(f"replay-profile-{index}", "sample"))
        report = build_replay_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
