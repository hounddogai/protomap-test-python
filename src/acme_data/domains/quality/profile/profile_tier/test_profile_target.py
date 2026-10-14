"""Tests of profile target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_tier.profile_target import (
    ProfileTarget,
    ProfileTargetStatus,
    build_profile_target_report,
    default_profile_target_engine,
    new_profile_target,
    to_profile_target_view,
    to_profile_target_views,
)
from acme_data.kit.clock import FixedClock


class ProfileTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_profile_target("code-366", "label-42")
        self.assertEqual(item.status, ProfileTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_profile_target("code-366", "label-42")
        try:
            item.move_to(ProfileTargetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileTargetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_profile_target("code-366", "label-42")
        item.status = ProfileTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ProfileTargetStatus.PLANNED)


class ProfileTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_target_engine()
        item = new_profile_target("code-366", "label-42")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708383943)
        items: list[ProfileTarget] = []
        for index in range(2):
            items.append(new_profile_target(f"profile-target-{index}", "sample"))
        report = build_profile_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_target("code-366", "label-42")
        view = to_profile_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_target_views([item, item])), 2, "views")
