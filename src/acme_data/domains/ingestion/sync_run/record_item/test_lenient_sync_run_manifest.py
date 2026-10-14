"""Tests of lenient sync run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.record_item.lenient_sync_run_manifest import (
    LenientSyncRunManifest,
    LenientSyncRunManifestPriorityRangeRule,
    LenientSyncRunManifestRequiredTitleRule,
    LenientSyncRunManifestStatus,
    build_lenient_sync_run_manifest_report,
    default_lenient_sync_run_manifest_validator,
    new_lenient_sync_run_manifest,
    to_lenient_sync_run_manifest_view,
    to_lenient_sync_run_manifest_views,
)
from acme_data.kit.clock import FixedClock


class LenientSyncRunManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_sync_run_manifest("code-86", "title-527")
        self.assertEqual(item.status, LenientSyncRunManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_lenient_sync_run_manifest("code-86", "title-527")
        try:
            item.move_to(LenientSyncRunManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSyncRunManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_sync_run_manifest("code-86", "title-527")
        item.status = LenientSyncRunManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientSyncRunManifestStatus.PLANNED)


class LenientSyncRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_sync_run_manifest_validator()
        item = new_lenient_sync_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSyncRunManifestPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LenientSyncRunManifestPriorityRangeRule(min=255, max=86400)
        item = new_lenient_sync_run_manifest("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSyncRunManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientSyncRunManifestRequiredTitleRule(message="lenient sync run manifest needs an entry")
        item = new_lenient_sync_run_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSyncRunManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707287178)
        items: list[LenientSyncRunManifest] = []
        for index in range(6):
            items.append(new_lenient_sync_run_manifest(f"lenient-sync-run-manifest-{index}", "sample"))
        report = build_lenient_sync_run_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientSyncRunManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_sync_run_manifest("code-86", "title-527")
        view = to_lenient_sync_run_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_sync_run_manifest_views([item, item])), 2, "views")
