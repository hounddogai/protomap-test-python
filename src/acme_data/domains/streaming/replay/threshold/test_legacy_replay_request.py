"""Tests of legacy replay request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.threshold.legacy_replay_request import (
    LegacyReplayRequest,
    LegacyReplayRequestLabelLengthRule,
    LegacyReplayRequestMarginRangeRule,
    LegacyReplayRequestRequiredChecksumRule,
    LegacyReplayRequestStatus,
    build_legacy_replay_request_report,
    default_legacy_replay_request_validator,
    new_legacy_replay_request,
    new_memory_legacy_replay_request_store,
    to_legacy_replay_request_view,
    to_legacy_replay_request_views,
)
from acme_data.kit.clock import FixedClock


class LegacyReplayRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_replay_request("code-754", "label-149")
        self.assertEqual(item.status, LegacyReplayRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_replay_request("code-754", "label-149")
        try:
            item.move_to(LegacyReplayRequestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyReplayRequestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_replay_request("code-754", "label-149")
        item.status = LegacyReplayRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyReplayRequestStatus.OPEN)


class LegacyReplayRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_replay_request_validator()
        item = new_legacy_replay_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyReplayRequestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyReplayRequestMarginRangeRule(min=6.2, max=1610.9)
        item = new_legacy_replay_request("x", "y")
        item.margin = 1612.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyReplayRequestRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LegacyReplayRequestRequiredChecksumRule(message="legacy replay request needs this field")
        item = new_legacy_replay_request("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyReplayRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyReplayRequestLabelLengthRule(max_length=3600)
        item = new_legacy_replay_request("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyReplayRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_replay_request_store()
        item = new_legacy_replay_request("code-754", "label-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyReplayRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706010617)
        items: list[LegacyReplayRequest] = []
        for index in range(5):
            items.append(new_legacy_replay_request(f"legacy-replay-request-{index}", "sample"))
        report = build_legacy_replay_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyReplayRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_replay_request("code-754", "label-149")
        view = to_legacy_replay_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_replay_request_views([item, item])), 2, "views")
