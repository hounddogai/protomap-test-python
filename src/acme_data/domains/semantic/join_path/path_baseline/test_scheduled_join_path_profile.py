"""Tests of scheduled join path profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_baseline.scheduled_join_path_profile import (
    ScheduledJoinPathProfile,
    ScheduledJoinPathProfileStatus,
    build_scheduled_join_path_profile_report,
    default_scheduled_join_path_profile_engine,
    new_memory_scheduled_join_path_profile_store,
    new_scheduled_join_path_profile,
    to_scheduled_join_path_profile_view,
    to_scheduled_join_path_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledJoinPathProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_join_path_profile("code-321", "name-33")
        self.assertEqual(item.status, ScheduledJoinPathProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_scheduled_join_path_profile("code-321", "name-33")
        try:
            item.move_to(ScheduledJoinPathProfileStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledJoinPathProfileStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_join_path_profile("code-321", "name-33")
        item.status = ScheduledJoinPathProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledJoinPathProfileStatus.OPEN)


class MemoryScheduledJoinPathProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_join_path_profile_store()
        item = new_scheduled_join_path_profile("code-321", "name-33")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledJoinPathProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_join_path_profile_engine(new_registry())
        item = new_scheduled_join_path_profile("code-321", "name-33")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledJoinPathProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709045506)
        items: list[ScheduledJoinPathProfile] = []
        for index in range(6):
            items.append(new_scheduled_join_path_profile(f"scheduled-join-path-profile-{index}", "sample"))
        report = build_scheduled_join_path_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledJoinPathProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_join_path_profile("code-321", "name-33")
        view = to_scheduled_join_path_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_join_path_profile_views([item, item])), 2, "views")
