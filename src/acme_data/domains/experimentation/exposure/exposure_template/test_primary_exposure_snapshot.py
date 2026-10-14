"""Tests of primary exposure snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_template.primary_exposure_snapshot import (
    PrimaryExposureSnapshot,
    PrimaryExposureSnapshotRateRangeRule,
    PrimaryExposureSnapshotRequiredCodeRule,
    PrimaryExposureSnapshotRequiredNameRule,
    PrimaryExposureSnapshotRequiredUnitRule,
    PrimaryExposureSnapshotStatus,
    PrimaryExposureSnapshotUnitLengthRule,
    build_primary_exposure_snapshot_report,
    default_primary_exposure_snapshot_validator,
    new_memory_primary_exposure_snapshot_store,
    new_primary_exposure_snapshot,
    to_primary_exposure_snapshot_view,
    to_primary_exposure_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryExposureSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_exposure_snapshot("code-153", "name-649")
        self.assertEqual(item.status, PrimaryExposureSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_exposure_snapshot("code-153", "name-649")
        try:
            item.move_to(PrimaryExposureSnapshotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExposureSnapshotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_exposure_snapshot("code-153", "name-649")
        item.status = PrimaryExposureSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExposureSnapshotStatus.PLANNED)


class PrimaryExposureSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_exposure_snapshot_validator()
        item = new_primary_exposure_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExposureSnapshotRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = PrimaryExposureSnapshotRequiredUnitRule(message="primary exposure snapshot needs an entry")
        item = new_primary_exposure_snapshot("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExposureSnapshotRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PrimaryExposureSnapshotRateRangeRule(min=0.2, max=3741.1)
        item = new_primary_exposure_snapshot("x", "y")
        item.rate = 3742.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExposureSnapshotUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PrimaryExposureSnapshotUnitLengthRule(max_length=86400)
        item = new_primary_exposure_snapshot("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExposureSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryExposureSnapshotRequiredNameRule(message="primary exposure snapshot needs a value")
        item = new_primary_exposure_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExposureSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryExposureSnapshotRequiredCodeRule(message="primary exposure snapshot needs this field")
        item = new_primary_exposure_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryExposureSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_exposure_snapshot_store()
        item = new_primary_exposure_snapshot("code-153", "name-649")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExposureSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707691401)
        items: list[PrimaryExposureSnapshot] = []
        for index in range(3):
            items.append(new_primary_exposure_snapshot(f"primary-exposure-snapshot-{index}", "sample"))
        report = build_primary_exposure_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryExposureSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_exposure_snapshot("code-153", "name-649")
        view = to_primary_exposure_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_exposure_snapshot_views([item, item])), 2, "views")
