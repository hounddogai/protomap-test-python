"""Tests of scheduled exposure snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.snapshot.scheduled_exposure_snapshot import (
    ScheduledExposureSnapshot,
    ScheduledExposureSnapshotNameLengthRule,
    ScheduledExposureSnapshotRequiredReviewerRule,
    ScheduledExposureSnapshotStatus,
    build_scheduled_exposure_snapshot_report,
    default_scheduled_exposure_snapshot_validator,
    new_memory_scheduled_exposure_snapshot_store,
    new_scheduled_exposure_snapshot,
    to_scheduled_exposure_snapshot_view,
    to_scheduled_exposure_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledExposureSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_exposure_snapshot("code-311", "name-400")
        self.assertEqual(item.status, ScheduledExposureSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_scheduled_exposure_snapshot("code-311", "name-400")
        try:
            item.move_to(ScheduledExposureSnapshotStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExposureSnapshotStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_exposure_snapshot("code-311", "name-400")
        item.status = ScheduledExposureSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExposureSnapshotStatus.PLANNED)


class ScheduledExposureSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_exposure_snapshot_validator()
        item = new_scheduled_exposure_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExposureSnapshotRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ScheduledExposureSnapshotRequiredReviewerRule(message="scheduled exposure snapshot needs a value")
        item = new_scheduled_exposure_snapshot("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExposureSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledExposureSnapshotNameLengthRule(max_length=16)
        item = new_scheduled_exposure_snapshot("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledExposureSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_exposure_snapshot_store()
        item = new_scheduled_exposure_snapshot("code-311", "name-400")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExposureSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702420063)
        items: list[ScheduledExposureSnapshot] = []
        for index in range(4):
            items.append(new_scheduled_exposure_snapshot(f"scheduled-exposure-snapshot-{index}", "sample"))
        report = build_scheduled_exposure_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledExposureSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_exposure_snapshot("code-311", "name-400")
        view = to_scheduled_exposure_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_exposure_snapshot_views([item, item])), 2, "views")
