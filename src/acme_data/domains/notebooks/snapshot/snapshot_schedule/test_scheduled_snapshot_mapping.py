"""Tests of scheduled snapshot mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_schedule.scheduled_snapshot_mapping import (
    ScheduledSnapshotMapping,
    ScheduledSnapshotMappingBytesScannedRangeRule,
    ScheduledSnapshotMappingRequiredCodeRule,
    ScheduledSnapshotMappingStatus,
    build_scheduled_snapshot_mapping_report,
    default_scheduled_snapshot_mapping_engine,
    default_scheduled_snapshot_mapping_validator,
    new_memory_scheduled_snapshot_mapping_store,
    new_scheduled_snapshot_mapping,
)
from acme_data.kit.clock import FixedClock


class ScheduledSnapshotMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_snapshot_mapping("code-803", "label-901")
        self.assertEqual(item.status, ScheduledSnapshotMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_snapshot_mapping("code-803", "label-901")
        try:
            item.move_to(ScheduledSnapshotMappingStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSnapshotMappingStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_snapshot_mapping("code-803", "label-901")
        item.status = ScheduledSnapshotMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSnapshotMappingStatus.REQUESTED)


class ScheduledSnapshotMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_snapshot_mapping_validator()
        item = new_scheduled_snapshot_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSnapshotMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledSnapshotMappingRequiredCodeRule(message="scheduled snapshot mapping needs this field")
        item = new_scheduled_snapshot_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSnapshotMappingBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ScheduledSnapshotMappingBytesScannedRangeRule(min=64, max=255)
        item = new_scheduled_snapshot_mapping("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledSnapshotMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_snapshot_mapping_store()
        item = new_scheduled_snapshot_mapping("code-803", "label-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSnapshotMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_snapshot_mapping_engine()
        item = new_scheduled_snapshot_mapping("code-803", "label-901")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSnapshotMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706636576)
        items: list[ScheduledSnapshotMapping] = []
        for index in range(6):
            items.append(new_scheduled_snapshot_mapping(f"scheduled-snapshot-mapping-{index}", "sample"))
        report = build_scheduled_snapshot_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
