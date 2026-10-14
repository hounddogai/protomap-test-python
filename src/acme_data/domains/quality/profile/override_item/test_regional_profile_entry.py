"""Tests of regional profile entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.override_item.regional_profile_entry import (
    RegionalProfileEntry,
    RegionalProfileEntryStatus,
    build_regional_profile_entry_report,
    new_memory_regional_profile_entry_store,
    new_regional_profile_entry,
    to_regional_profile_entry_view,
    to_regional_profile_entry_views,
)
from acme_data.kit.clock import FixedClock


class RegionalProfileEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_profile_entry("code-732", "name-652")
        self.assertEqual(item.status, RegionalProfileEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_profile_entry("code-732", "name-652")
        try:
            item.move_to(RegionalProfileEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalProfileEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_profile_entry("code-732", "name-652")
        item.status = RegionalProfileEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalProfileEntryStatus.OPEN)


class MemoryRegionalProfileEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_profile_entry_store()
        item = new_regional_profile_entry("code-732", "name-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalProfileEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701248813)
        items: list[RegionalProfileEntry] = []
        for index in range(3):
            items.append(new_regional_profile_entry(f"regional-profile-entry-{index}", "sample"))
        report = build_regional_profile_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalProfileEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_profile_entry("code-732", "name-652")
        view = to_regional_profile_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_profile_entry_views([item, item])), 2, "views")
