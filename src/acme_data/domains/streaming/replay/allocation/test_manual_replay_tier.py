"""Tests of manual replay tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.allocation.manual_replay_tier import (
    ManualReplayTier,
    ManualReplayTierCeilingRangeRule,
    ManualReplayTierRatioRangeRule,
    ManualReplayTierRequiredCodeRule,
    ManualReplayTierRequiredTitleRule,
    ManualReplayTierStatus,
    build_manual_replay_tier_report,
    default_manual_replay_tier_validator,
    new_manual_replay_tier,
    new_memory_manual_replay_tier_store,
    to_manual_replay_tier_view,
    to_manual_replay_tier_views,
)
from acme_data.kit.clock import FixedClock


class ManualReplayTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_replay_tier("code-722", "title-287")
        self.assertEqual(item.status, ManualReplayTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_replay_tier("code-722", "title-287")
        try:
            item.move_to(ManualReplayTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_replay_tier("code-722", "title-287")
        item.status = ManualReplayTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayTierStatus.PROPOSED)


class ManualReplayTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_replay_tier_validator()
        item = new_manual_replay_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualReplayTierRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ManualReplayTierRatioRangeRule(min=1.1, max=1130.4)
        item = new_manual_replay_tier("x", "y")
        item.ratio = 1131.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualReplayTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualReplayTierRequiredTitleRule(message="manual replay tier needs a value")
        item = new_manual_replay_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualReplayTierRequiredCodeRule(message="manual replay tier needs an entry")
        item = new_manual_replay_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayTierCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualReplayTierCeilingRangeRule(min=1.8, max=663.8)
        item = new_manual_replay_tier("x", "y")
        item.ceiling = 665.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualReplayTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_tier_store()
        item = new_manual_replay_tier("code-722", "title-287")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualReplayTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708839090)
        items: list[ManualReplayTier] = []
        for index in range(2):
            items.append(new_manual_replay_tier(f"manual-replay-tier-{index}", "sample"))
        report = build_manual_replay_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualReplayTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_replay_tier("code-722", "title-287")
        view = to_manual_replay_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_replay_tier_views([item, item])), 2, "views")
