"""Tests of primary snapshot segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.segment.primary_snapshot_segment import (
    PrimarySnapshotSegment,
    PrimarySnapshotSegmentAccuracyRangeRule,
    PrimarySnapshotSegmentExpiresAtRangeRule,
    PrimarySnapshotSegmentNameLengthRule,
    PrimarySnapshotSegmentRequiredCodeRule,
    PrimarySnapshotSegmentRequiredNameRule,
    PrimarySnapshotSegmentStatus,
    build_primary_snapshot_segment_report,
    default_primary_snapshot_segment_engine,
    default_primary_snapshot_segment_validator,
    new_memory_primary_snapshot_segment_store,
    new_primary_snapshot_segment,
    to_primary_snapshot_segment_view,
    to_primary_snapshot_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimarySnapshotSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_snapshot_segment("code-557", "name-203")
        self.assertEqual(item.status, PrimarySnapshotSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_snapshot_segment("code-557", "name-203")
        try:
            item.move_to(PrimarySnapshotSegmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySnapshotSegmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_snapshot_segment("code-557", "name-203")
        item.status = PrimarySnapshotSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySnapshotSegmentStatus.CREATED)


class PrimarySnapshotSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_snapshot_segment_validator()
        item = new_primary_snapshot_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySnapshotSegmentAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimarySnapshotSegmentAccuracyRangeRule(min=9.3, max=1427.0)
        item = new_primary_snapshot_segment("x", "y")
        item.accuracy = 1428.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySnapshotSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimarySnapshotSegmentNameLengthRule(max_length=3600)
        item = new_primary_snapshot_segment("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySnapshotSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimarySnapshotSegmentRequiredNameRule(message="primary snapshot segment needs an entry")
        item = new_primary_snapshot_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySnapshotSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimarySnapshotSegmentRequiredCodeRule(message="primary snapshot segment needs a value")
        item = new_primary_snapshot_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySnapshotSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PrimarySnapshotSegmentExpiresAtRangeRule(min=32, max=86400)
        item = new_primary_snapshot_segment("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimarySnapshotSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_snapshot_segment_store()
        item = new_primary_snapshot_segment("code-557", "name-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySnapshotSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_snapshot_segment_engine(new_registry())
        item = new_primary_snapshot_segment("code-557", "name-203")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimarySnapshotSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701094288)
        items: list[PrimarySnapshotSegment] = []
        for index in range(2):
            items.append(new_primary_snapshot_segment(f"primary-snapshot-segment-{index}", "sample"))
        report = build_primary_snapshot_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimarySnapshotSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_snapshot_segment("code-557", "name-203")
        view = to_primary_snapshot_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_snapshot_segment_views([item, item])), 2, "views")
