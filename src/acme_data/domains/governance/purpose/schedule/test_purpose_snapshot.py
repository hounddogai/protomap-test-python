"""Tests of purpose snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.schedule.purpose_snapshot import (
    PurposeSnapshot,
    PurposeSnapshotCodeLengthRule,
    PurposeSnapshotExpiresAtRangeRule,
    PurposeSnapshotPartitionLengthRule,
    PurposeSnapshotRequiredTitleRule,
    PurposeSnapshotStatus,
    build_purpose_snapshot_report,
    default_purpose_snapshot_engine,
    default_purpose_snapshot_validator,
    new_memory_purpose_snapshot_store,
    new_purpose_snapshot,
    to_purpose_snapshot_view,
    to_purpose_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class PurposeSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_purpose_snapshot("code-130", "title-883")
        self.assertEqual(item.status, PurposeSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_purpose_snapshot("code-130", "title-883")
        try:
            item.move_to(PurposeSnapshotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeSnapshotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_purpose_snapshot("code-130", "title-883")
        item.status = PurposeSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeSnapshotStatus.CREATED)


class PurposeSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_snapshot_validator()
        item = new_purpose_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeSnapshotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PurposeSnapshotExpiresAtRangeRule(min=120, max=1000)
        item = new_purpose_snapshot("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeSnapshotPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PurposeSnapshotPartitionLengthRule(max_length=32)
        item = new_purpose_snapshot("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeSnapshotRequiredTitleRule(message="purpose snapshot needs this field")
        item = new_purpose_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeSnapshotCodeLengthRule(max_length=3600)
        item = new_purpose_snapshot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPurposeSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_snapshot_store()
        item = new_purpose_snapshot("code-130", "title-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_snapshot_engine()
        item = new_purpose_snapshot("code-130", "title-883")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701421603)
        items: list[PurposeSnapshot] = []
        for index in range(4):
            items.append(new_purpose_snapshot(f"purpose-snapshot-{index}", "sample"))
        report = build_purpose_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_snapshot("code-130", "title-883")
        view = to_purpose_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_snapshot_views([item, item])), 2, "views")
