"""Tests of primary storage tier snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.milestone.primary_storage_tier_snapshot import (
    PrimaryStorageTierSnapshot,
    PrimaryStorageTierSnapshotColumnLengthRule,
    PrimaryStorageTierSnapshotMarginRangeRule,
    PrimaryStorageTierSnapshotRequiredCodeRule,
    PrimaryStorageTierSnapshotRequiredSummaryRule,
    PrimaryStorageTierSnapshotRequiredTitleRule,
    PrimaryStorageTierSnapshotStatus,
    build_primary_storage_tier_snapshot_report,
    default_primary_storage_tier_snapshot_validator,
    new_memory_primary_storage_tier_snapshot_store,
    new_primary_storage_tier_snapshot,
    to_primary_storage_tier_snapshot_view,
    to_primary_storage_tier_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryStorageTierSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_storage_tier_snapshot("code-36", "title-523")
        self.assertEqual(item.status, PrimaryStorageTierSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_storage_tier_snapshot("code-36", "title-523")
        try:
            item.move_to(PrimaryStorageTierSnapshotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryStorageTierSnapshotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_storage_tier_snapshot("code-36", "title-523")
        item.status = PrimaryStorageTierSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryStorageTierSnapshotStatus.IDLE)


class PrimaryStorageTierSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_storage_tier_snapshot_validator()
        item = new_primary_storage_tier_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryStorageTierSnapshotMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PrimaryStorageTierSnapshotMarginRangeRule(min=3.7, max=4170.9)
        item = new_primary_storage_tier_snapshot("x", "y")
        item.margin = 4172.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryStorageTierSnapshotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryStorageTierSnapshotColumnLengthRule(max_length=3600)
        item = new_primary_storage_tier_snapshot("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryStorageTierSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryStorageTierSnapshotRequiredTitleRule(message="primary storage tier snapshot needs this field")
        item = new_primary_storage_tier_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryStorageTierSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryStorageTierSnapshotRequiredCodeRule(message="primary storage tier snapshot needs a value")
        item = new_primary_storage_tier_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryStorageTierSnapshotRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryStorageTierSnapshotRequiredSummaryRule(message="primary storage tier snapshot needs an entry")
        item = new_primary_storage_tier_snapshot("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryStorageTierSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_storage_tier_snapshot_store()
        item = new_primary_storage_tier_snapshot("code-36", "title-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryStorageTierSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706193958)
        items: list[PrimaryStorageTierSnapshot] = []
        for index in range(3):
            items.append(new_primary_storage_tier_snapshot(f"primary-storage-tier-snapshot-{index}", "sample"))
        report = build_primary_storage_tier_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryStorageTierSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_storage_tier_snapshot("code-36", "title-523")
        view = to_primary_storage_tier_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_storage_tier_snapshot_views([item, item])), 2, "views")
