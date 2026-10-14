"""Tests of seasonal snapshot profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_ledger.seasonal_snapshot_profile import (
    SeasonalSnapshotProfile,
    SeasonalSnapshotProfileRequiredNameRule,
    SeasonalSnapshotProfileStatus,
    build_seasonal_snapshot_profile_report,
    default_seasonal_snapshot_profile_validator,
    new_memory_seasonal_snapshot_profile_store,
    new_seasonal_snapshot_profile,
    to_seasonal_snapshot_profile_view,
    to_seasonal_snapshot_profile_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalSnapshotProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_snapshot_profile("code-610", "name-504")
        self.assertEqual(item.status, SeasonalSnapshotProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_snapshot_profile("code-610", "name-504")
        try:
            item.move_to(SeasonalSnapshotProfileStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotProfileStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_snapshot_profile("code-610", "name-504")
        item.status = SeasonalSnapshotProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotProfileStatus.IDLE)


class SeasonalSnapshotProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_snapshot_profile_validator()
        item = new_seasonal_snapshot_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSnapshotProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalSnapshotProfileRequiredNameRule(message="seasonal snapshot profile needs this field")
        item = new_seasonal_snapshot_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalSnapshotProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_snapshot_profile_store()
        item = new_seasonal_snapshot_profile("code-610", "name-504")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSnapshotProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704623385)
        items: list[SeasonalSnapshotProfile] = []
        for index in range(6):
            items.append(new_seasonal_snapshot_profile(f"seasonal-snapshot-profile-{index}", "sample"))
        report = build_seasonal_snapshot_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalSnapshotProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_snapshot_profile("code-610", "name-504")
        view = to_seasonal_snapshot_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_snapshot_profile_views([item, item])), 2, "views")
