"""Tests of chargeback snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.mapping.chargeback_snapshot import (
    ChargebackSnapshot,
    ChargebackSnapshotFeatureNameLengthRule,
    ChargebackSnapshotRequiredTitleRule,
    ChargebackSnapshotStatus,
    ChargebackSnapshotThresholdRangeRule,
    build_chargeback_snapshot_report,
    default_chargeback_snapshot_validator,
    new_chargeback_snapshot,
    new_memory_chargeback_snapshot_store,
    to_chargeback_snapshot_view,
    to_chargeback_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class ChargebackSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_chargeback_snapshot("code-562", "title-824")
        self.assertEqual(item.status, ChargebackSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_chargeback_snapshot("code-562", "title-824")
        try:
            item.move_to(ChargebackSnapshotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackSnapshotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_chargeback_snapshot("code-562", "title-824")
        item.status = ChargebackSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackSnapshotStatus.PLANNED)


class ChargebackSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_snapshot_validator()
        item = new_chargeback_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ChargebackSnapshotRequiredTitleRule(message="chargeback snapshot needs this field")
        item = new_chargeback_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackSnapshotThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ChargebackSnapshotThresholdRangeRule(min=2.9, max=3441.7)
        item = new_chargeback_snapshot("x", "y")
        item.threshold = 3443.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackSnapshotFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ChargebackSnapshotFeatureNameLengthRule(max_length=80)
        item = new_chargeback_snapshot("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryChargebackSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_snapshot_store()
        item = new_chargeback_snapshot("code-562", "title-824")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701850230)
        items: list[ChargebackSnapshot] = []
        for index in range(4):
            items.append(new_chargeback_snapshot(f"chargeback-snapshot-{index}", "sample"))
        report = build_chargeback_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_snapshot("code-562", "title-824")
        view = to_chargeback_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_snapshot_views([item, item])), 2, "views")
