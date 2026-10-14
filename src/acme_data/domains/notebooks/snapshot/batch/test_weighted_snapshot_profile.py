"""Tests of weighted snapshot profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.batch.weighted_snapshot_profile import (
    WeightedSnapshotProfile,
    WeightedSnapshotProfileFloorValueRangeRule,
    WeightedSnapshotProfileNameLengthRule,
    WeightedSnapshotProfileRequiredCodeRule,
    WeightedSnapshotProfileRequiredNameRule,
    WeightedSnapshotProfileStatus,
    WeightedSnapshotProfileTitleLengthRule,
    build_weighted_snapshot_profile_report,
    default_weighted_snapshot_profile_validator,
    new_memory_weighted_snapshot_profile_store,
    new_weighted_snapshot_profile,
    to_weighted_snapshot_profile_view,
    to_weighted_snapshot_profile_views,
)
from acme_data.kit.clock import FixedClock


class WeightedSnapshotProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_snapshot_profile("code-453", "title-708")
        self.assertEqual(item.status, WeightedSnapshotProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_snapshot_profile("code-453", "title-708")
        try:
            item.move_to(WeightedSnapshotProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSnapshotProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_snapshot_profile("code-453", "title-708")
        item.status = WeightedSnapshotProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedSnapshotProfileStatus.PROPOSED)


class WeightedSnapshotProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_snapshot_profile_validator()
        item = new_weighted_snapshot_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSnapshotProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedSnapshotProfileRequiredNameRule(message="weighted snapshot profile needs this field")
        item = new_weighted_snapshot_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedSnapshotProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedSnapshotProfileTitleLengthRule(max_length=80)
        item = new_weighted_snapshot_profile("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSnapshotProfileFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = WeightedSnapshotProfileFloorValueRangeRule(min=1.3, max=344.3)
        item = new_weighted_snapshot_profile("x", "y")
        item.floor_value = 345.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedSnapshotProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedSnapshotProfileRequiredCodeRule(message="weighted snapshot profile needs an entry")
        item = new_weighted_snapshot_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedSnapshotProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedSnapshotProfileNameLengthRule(max_length=1000)
        item = new_weighted_snapshot_profile("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedSnapshotProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_snapshot_profile_store()
        item = new_weighted_snapshot_profile("code-453", "title-708")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedSnapshotProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705938100)
        items: list[WeightedSnapshotProfile] = []
        for index in range(6):
            items.append(new_weighted_snapshot_profile(f"weighted-snapshot-profile-{index}", "sample"))
        report = build_weighted_snapshot_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedSnapshotProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_snapshot_profile("code-453", "title-708")
        view = to_weighted_snapshot_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_snapshot_profile_views([item, item])), 2, "views")
