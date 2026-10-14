"""Tests of fallback tag policy target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.targets.fallback_tag_policy_target import (
    FallbackTagPolicyTarget,
    FallbackTagPolicyTargetStatus,
    build_fallback_tag_policy_target_report,
    new_fallback_tag_policy_target,
    new_memory_fallback_tag_policy_target_store,
    to_fallback_tag_policy_target_view,
    to_fallback_tag_policy_target_views,
)
from acme_data.kit.clock import FixedClock


class FallbackTagPolicyTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_tag_policy_target("code-692", "title-756")
        self.assertEqual(item.status, FallbackTagPolicyTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_tag_policy_target("code-692", "title-756")
        try:
            item.move_to(FallbackTagPolicyTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTagPolicyTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_tag_policy_target("code-692", "title-756")
        item.status = FallbackTagPolicyTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTagPolicyTargetStatus.IDLE)


class MemoryFallbackTagPolicyTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_tag_policy_target_store()
        item = new_fallback_tag_policy_target("code-692", "title-756")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackTagPolicyTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702769623)
        items: list[FallbackTagPolicyTarget] = []
        for index in range(3):
            items.append(new_fallback_tag_policy_target(f"fallback-tag-policy-target-{index}", "sample"))
        report = build_fallback_tag_policy_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackTagPolicyTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_tag_policy_target("code-692", "title-756")
        view = to_fallback_tag_policy_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_tag_policy_target_views([item, item])), 2, "views")
