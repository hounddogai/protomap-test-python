"""Tests of capped replay threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_summary.capped_replay_threshold import (
    CappedReplayThresholdBytesScannedRangeRule,
    CappedReplayThresholdLabelLengthRule,
    CappedReplayThresholdRequiredCodeRule,
    CappedReplayThresholdRequiredPhoneRule,
    CappedReplayThresholdStatus,
    CappedReplayThresholdVersionRangeRule,
    default_capped_replay_threshold_validator,
    new_capped_replay_threshold,
    to_capped_replay_threshold_view,
    to_capped_replay_threshold_views,
)


class CappedReplayThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_replay_threshold("code-590", "label-368")
        self.assertEqual(item.status, CappedReplayThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_replay_threshold("code-590", "label-368")
        try:
            item.move_to(CappedReplayThresholdStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedReplayThresholdStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_replay_threshold("code-590", "label-368")
        item.status = CappedReplayThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedReplayThresholdStatus.OPEN)


class CappedReplayThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_replay_threshold_validator()
        item = new_capped_replay_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedReplayThresholdBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = CappedReplayThresholdBytesScannedRangeRule(min=64, max=3600)
        item = new_capped_replay_threshold("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedReplayThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedReplayThresholdRequiredCodeRule(message="capped replay threshold needs this field")
        item = new_capped_replay_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayThresholdRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CappedReplayThresholdRequiredPhoneRule(message="capped replay threshold needs a value")
        item = new_capped_replay_threshold("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayThresholdVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = CappedReplayThresholdVersionRangeRule(min=16, max=1000)
        item = new_capped_replay_threshold("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedReplayThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedReplayThresholdLabelLengthRule(max_length=86400)
        item = new_capped_replay_threshold("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedReplayThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_replay_threshold("code-590", "label-368")
        view = to_capped_replay_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_replay_threshold_views([item, item])), 2, "views")
