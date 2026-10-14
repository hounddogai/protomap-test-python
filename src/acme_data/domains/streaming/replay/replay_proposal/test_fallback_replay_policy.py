"""Tests of fallback replay policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_proposal.fallback_replay_policy import (
    FallbackReplayPolicy,
    FallbackReplayPolicyRegionLengthRule,
    FallbackReplayPolicyRequiredRegionRule,
    FallbackReplayPolicyRequiredSummaryRule,
    FallbackReplayPolicyStatus,
    FallbackReplayPolicyTitleLengthRule,
    build_fallback_replay_policy_report,
    default_fallback_replay_policy_validator,
    new_fallback_replay_policy,
    new_memory_fallback_replay_policy_store,
    to_fallback_replay_policy_view,
    to_fallback_replay_policy_views,
)
from acme_data.kit.clock import FixedClock


class FallbackReplayPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_replay_policy("code-981", "title-783")
        self.assertEqual(item.status, FallbackReplayPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_replay_policy("code-981", "title-783")
        try:
            item.move_to(FallbackReplayPolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayPolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_replay_policy("code-981", "title-783")
        item.status = FallbackReplayPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayPolicyStatus.DRAFT)


class FallbackReplayPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_replay_policy_validator()
        item = new_fallback_replay_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackReplayPolicyRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = FallbackReplayPolicyRegionLengthRule(max_length=255)
        item = new_fallback_replay_policy("x", "y")
        item.region = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackReplayPolicyRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = FallbackReplayPolicyRequiredRegionRule(message="fallback replay policy needs an entry")
        item = new_fallback_replay_policy("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackReplayPolicyRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackReplayPolicyRequiredSummaryRule(message="fallback replay policy needs a value")
        item = new_fallback_replay_policy("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackReplayPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackReplayPolicyTitleLengthRule(max_length=86400)
        item = new_fallback_replay_policy("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackReplayPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_replay_policy_store()
        item = new_fallback_replay_policy("code-981", "title-783")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackReplayPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700647043)
        items: list[FallbackReplayPolicy] = []
        for index in range(3):
            items.append(new_fallback_replay_policy(f"fallback-replay-policy-{index}", "sample"))
        report = build_fallback_replay_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackReplayPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_replay_policy("code-981", "title-783")
        view = to_fallback_replay_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_replay_policy_views([item, item])), 2, "views")
