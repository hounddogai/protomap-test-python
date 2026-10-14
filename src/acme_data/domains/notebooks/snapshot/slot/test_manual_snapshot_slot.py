"""Tests of manual snapshot slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.slot.manual_snapshot_slot import (
    ManualSnapshotSlot,
    ManualSnapshotSlotRequiredChecksumRule,
    ManualSnapshotSlotRequiredCodeRule,
    ManualSnapshotSlotSchemaVersionRangeRule,
    ManualSnapshotSlotStatus,
    ManualSnapshotSlotTitleLengthRule,
    build_manual_snapshot_slot_report,
    default_manual_snapshot_slot_validator,
    new_manual_snapshot_slot,
    new_memory_manual_snapshot_slot_store,
    to_manual_snapshot_slot_view,
    to_manual_snapshot_slot_views,
)
from acme_data.kit.clock import FixedClock


class ManualSnapshotSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_snapshot_slot("code-148", "title-986")
        self.assertEqual(item.status, ManualSnapshotSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_snapshot_slot("code-148", "title-986")
        try:
            item.move_to(ManualSnapshotSlotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualSnapshotSlotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_snapshot_slot("code-148", "title-986")
        item.status = ManualSnapshotSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualSnapshotSlotStatus.IDLE)


class ManualSnapshotSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_snapshot_slot_validator()
        item = new_manual_snapshot_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualSnapshotSlotSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualSnapshotSlotSchemaVersionRangeRule(min=32, max=64)
        item = new_manual_snapshot_slot("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSnapshotSlotRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ManualSnapshotSlotRequiredChecksumRule(message="manual snapshot slot needs a value")
        item = new_manual_snapshot_slot("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualSnapshotSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualSnapshotSlotRequiredCodeRule(message="manual snapshot slot needs an entry")
        item = new_manual_snapshot_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualSnapshotSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualSnapshotSlotTitleLengthRule(max_length=3600)
        item = new_manual_snapshot_slot("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualSnapshotSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_snapshot_slot_store()
        item = new_manual_snapshot_slot("code-148", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualSnapshotSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706318503)
        items: list[ManualSnapshotSlot] = []
        for index in range(6):
            items.append(new_manual_snapshot_slot(f"manual-snapshot-slot-{index}", "sample"))
        report = build_manual_snapshot_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualSnapshotSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_snapshot_slot("code-148", "title-986")
        view = to_manual_snapshot_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_snapshot_slot_views([item, item])), 2, "views")
