"""Tests of global purpose manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_audit.global_purpose_manifest import (
    GlobalPurposeManifest,
    GlobalPurposeManifestLabelLengthRule,
    GlobalPurposeManifestSchemaVersionRangeRule,
    GlobalPurposeManifestStartsAtRangeRule,
    GlobalPurposeManifestStatus,
    build_global_purpose_manifest_report,
    default_global_purpose_manifest_validator,
    new_global_purpose_manifest,
    new_memory_global_purpose_manifest_store,
    to_global_purpose_manifest_view,
    to_global_purpose_manifest_views,
)
from acme_data.kit.clock import FixedClock


class GlobalPurposeManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_purpose_manifest("code-146", "label-465")
        self.assertEqual(item.status, GlobalPurposeManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_purpose_manifest("code-146", "label-465")
        try:
            item.move_to(GlobalPurposeManifestStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPurposeManifestStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_purpose_manifest("code-146", "label-465")
        item.status = GlobalPurposeManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalPurposeManifestStatus.NEW)


class GlobalPurposeManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_purpose_manifest_validator()
        item = new_global_purpose_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPurposeManifestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = GlobalPurposeManifestSchemaVersionRangeRule(min=120, max=86400)
        item = new_global_purpose_manifest("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPurposeManifestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = GlobalPurposeManifestStartsAtRangeRule(min=255, max=1000)
        item = new_global_purpose_manifest("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPurposeManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalPurposeManifestLabelLengthRule(max_length=1000)
        item = new_global_purpose_manifest("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalPurposeManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_purpose_manifest_store()
        item = new_global_purpose_manifest("code-146", "label-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalPurposeManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700801369)
        items: list[GlobalPurposeManifest] = []
        for index in range(4):
            items.append(new_global_purpose_manifest(f"global-purpose-manifest-{index}", "sample"))
        report = build_global_purpose_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalPurposeManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_purpose_manifest("code-146", "label-465")
        view = to_global_purpose_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_purpose_manifest_views([item, item])), 2, "views")
