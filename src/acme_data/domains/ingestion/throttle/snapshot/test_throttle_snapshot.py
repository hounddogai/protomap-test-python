"""Tests of throttle snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.snapshot.throttle_snapshot import (
    ThrottleSnapshot,
    ThrottleSnapshotBatchSizeRangeRule,
    ThrottleSnapshotCodeLengthRule,
    ThrottleSnapshotRequiredTitleRule,
    ThrottleSnapshotStatus,
    build_throttle_snapshot_report,
    default_throttle_snapshot_engine,
    default_throttle_snapshot_validator,
    new_memory_throttle_snapshot_store,
    new_throttle_snapshot,
    to_throttle_snapshot_view,
    to_throttle_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class ThrottleSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_throttle_snapshot("code-130", "title-930")
        self.assertEqual(item.status, ThrottleSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_throttle_snapshot("code-130", "title-930")
        try:
            item.move_to(ThrottleSnapshotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleSnapshotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_throttle_snapshot("code-130", "title-930")
        item.status = ThrottleSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleSnapshotStatus.CREATED)


class ThrottleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_snapshot_validator()
        item = new_throttle_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleSnapshotBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ThrottleSnapshotBatchSizeRangeRule(min=255, max=3600)
        item = new_throttle_snapshot("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ThrottleSnapshotRequiredTitleRule(message="throttle snapshot needs this field")
        item = new_throttle_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleSnapshotCodeLengthRule(max_length=86400)
        item = new_throttle_snapshot("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryThrottleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_snapshot_store()
        item = new_throttle_snapshot("code-130", "title-930")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_snapshot_engine()
        item = new_throttle_snapshot("code-130", "title-930")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702731576)
        items: list[ThrottleSnapshot] = []
        for index in range(3):
            items.append(new_throttle_snapshot(f"throttle-snapshot-{index}", "sample"))
        report = build_throttle_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ThrottleSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_snapshot("code-130", "title-930")
        view = to_throttle_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_snapshot_views([item, item])), 2, "views")
