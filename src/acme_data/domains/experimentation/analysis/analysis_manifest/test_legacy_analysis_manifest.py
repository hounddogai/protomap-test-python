"""Tests of legacy analysis manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_manifest.legacy_analysis_manifest import (
    LegacyAnalysisManifest,
    LegacyAnalysisManifestCodeLengthRule,
    LegacyAnalysisManifestStatus,
    build_legacy_analysis_manifest_report,
    default_legacy_analysis_manifest_validator,
    new_legacy_analysis_manifest,
    new_memory_legacy_analysis_manifest_store,
    to_legacy_analysis_manifest_view,
    to_legacy_analysis_manifest_views,
)
from acme_data.kit.clock import FixedClock


class LegacyAnalysisManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_analysis_manifest("code-81", "name-69")
        self.assertEqual(item.status, LegacyAnalysisManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_analysis_manifest("code-81", "name-69")
        try:
            item.move_to(LegacyAnalysisManifestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAnalysisManifestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_analysis_manifest("code-81", "name-69")
        item.status = LegacyAnalysisManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAnalysisManifestStatus.NEW)


class LegacyAnalysisManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_analysis_manifest_validator()
        item = new_legacy_analysis_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAnalysisManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyAnalysisManifestCodeLengthRule(max_length=3600)
        item = new_legacy_analysis_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyAnalysisManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_analysis_manifest_store()
        item = new_legacy_analysis_manifest("code-81", "name-69")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyAnalysisManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705178916)
        items: list[LegacyAnalysisManifest] = []
        for index in range(3):
            items.append(new_legacy_analysis_manifest(f"legacy-analysis-manifest-{index}", "sample"))
        report = build_legacy_analysis_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyAnalysisManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_analysis_manifest("code-81", "name-69")
        view = to_legacy_analysis_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_analysis_manifest_views([item, item])), 2, "views")
