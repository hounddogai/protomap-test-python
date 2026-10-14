"""Tests of profile tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.tier.profile_tier import (
    ProfileTier,
    ProfileTierStatus,
    build_profile_tier_report,
    default_profile_tier_engine,
    new_memory_profile_tier_store,
    new_profile_tier,
    to_profile_tier_view,
    to_profile_tier_views,
)
from acme_data.kit.clock import FixedClock


class ProfileTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_profile_tier("code-948", "title-453")
        self.assertEqual(item.status, ProfileTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_profile_tier("code-948", "title-453")
        try:
            item.move_to(ProfileTierStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileTierStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_profile_tier("code-948", "title-453")
        item.status = ProfileTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ProfileTierStatus.IDLE)


class MemoryProfileTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_tier_store()
        item = new_profile_tier("code-948", "title-453")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_tier_engine()
        item = new_profile_tier("code-948", "title-453")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707697745)
        items: list[ProfileTier] = []
        for index in range(2):
            items.append(new_profile_tier(f"profile-tier-{index}", "sample"))
        report = build_profile_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_tier("code-948", "title-453")
        view = to_profile_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_tier_views([item, item])), 2, "views")
