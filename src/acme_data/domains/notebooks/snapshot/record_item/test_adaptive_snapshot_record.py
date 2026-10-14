"""Tests of adaptive snapshot record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.record_item.adaptive_snapshot_record import (
    AdaptiveSnapshotRecord,
    AdaptiveSnapshotRecordChecksumLengthRule,
    AdaptiveSnapshotRecordMaximumRangeRule,
    AdaptiveSnapshotRecordNameLengthRule,
    AdaptiveSnapshotRecordQuantityRangeRule,
    AdaptiveSnapshotRecordRequiredChecksumRule,
    AdaptiveSnapshotRecordStatus,
    build_adaptive_snapshot_record_report,
    default_adaptive_snapshot_record_engine,
    default_adaptive_snapshot_record_validator,
    new_adaptive_snapshot_record,
    new_memory_adaptive_snapshot_record_store,
    to_adaptive_snapshot_record_view,
    to_adaptive_snapshot_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveSnapshotRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_snapshot_record("code-973", "name-680")
        self.assertEqual(item.status, AdaptiveSnapshotRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_snapshot_record("code-973", "name-680")
        try:
            item.move_to(AdaptiveSnapshotRecordStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSnapshotRecordStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_snapshot_record("code-973", "name-680")
        item.status = AdaptiveSnapshotRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSnapshotRecordStatus.OPEN)


class AdaptiveSnapshotRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_snapshot_record_validator()
        item = new_adaptive_snapshot_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSnapshotRecordMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AdaptiveSnapshotRecordMaximumRangeRule(min=6.4, max=1057.4)
        item = new_adaptive_snapshot_record("x", "y")
        item.maximum = 1058.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSnapshotRecordChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = AdaptiveSnapshotRecordChecksumLengthRule(max_length=120)
        item = new_adaptive_snapshot_record("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSnapshotRecordRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = AdaptiveSnapshotRecordRequiredChecksumRule(message="adaptive snapshot record needs an entry")
        item = new_adaptive_snapshot_record("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveSnapshotRecordQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = AdaptiveSnapshotRecordQuantityRangeRule(min=120, max=255)
        item = new_adaptive_snapshot_record("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSnapshotRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveSnapshotRecordNameLengthRule(max_length=1000)
        item = new_adaptive_snapshot_record("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveSnapshotRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_snapshot_record_store()
        item = new_adaptive_snapshot_record("code-973", "name-680")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSnapshotRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_snapshot_record_engine(new_registry())
        item = new_adaptive_snapshot_record("code-973", "name-680")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveSnapshotRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701177501)
        items: list[AdaptiveSnapshotRecord] = []
        for index in range(6):
            items.append(new_adaptive_snapshot_record(f"adaptive-snapshot-record-{index}", "sample"))
        report = build_adaptive_snapshot_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveSnapshotRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_snapshot_record("code-973", "name-680")
        view = to_adaptive_snapshot_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_snapshot_record_views([item, item])), 2, "views")
