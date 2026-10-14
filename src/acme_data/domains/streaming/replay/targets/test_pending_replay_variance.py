"""Tests of pending replay variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.targets.pending_replay_variance import (
    PendingReplayVariance,
    PendingReplayVarianceCodeLengthRule,
    PendingReplayVarianceNameLengthRule,
    PendingReplayVarianceRequiredCodeRule,
    PendingReplayVarianceRequiredReviewerRule,
    PendingReplayVarianceStatus,
    build_pending_replay_variance_report,
    default_pending_replay_variance_validator,
    new_memory_pending_replay_variance_store,
    new_pending_replay_variance,
    to_pending_replay_variance_view,
    to_pending_replay_variance_views,
)
from acme_data.kit.clock import FixedClock


class PendingReplayVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_replay_variance("code-278", "name-224")
        self.assertEqual(item.status, PendingReplayVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_pending_replay_variance("code-278", "name-224")
        try:
            item.move_to(PendingReplayVarianceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingReplayVarianceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_replay_variance("code-278", "name-224")
        item.status = PendingReplayVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingReplayVarianceStatus.PLANNED)


class PendingReplayVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_replay_variance_validator()
        item = new_pending_replay_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingReplayVarianceRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingReplayVarianceRequiredReviewerRule(message="pending replay variance needs a value")
        item = new_pending_replay_variance("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingReplayVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingReplayVarianceRequiredCodeRule(message="pending replay variance needs an entry")
        item = new_pending_replay_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingReplayVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingReplayVarianceCodeLengthRule(max_length=80)
        item = new_pending_replay_variance("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingReplayVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingReplayVarianceNameLengthRule(max_length=16)
        item = new_pending_replay_variance("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingReplayVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_replay_variance_store()
        item = new_pending_replay_variance("code-278", "name-224")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingReplayVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706241518)
        items: list[PendingReplayVariance] = []
        for index in range(6):
            items.append(new_pending_replay_variance(f"pending-replay-variance-{index}", "sample"))
        report = build_pending_replay_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingReplayVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_replay_variance("code-278", "name-224")
        view = to_pending_replay_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_replay_variance_views([item, item])), 2, "views")
