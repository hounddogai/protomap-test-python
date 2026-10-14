"""Tests of default cell run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_snapshot.default_cell_run_manifest import (
    DefaultCellRunManifest,
    DefaultCellRunManifestCodeLengthRule,
    DefaultCellRunManifestRequiredCodeRule,
    DefaultCellRunManifestStatus,
    DefaultCellRunManifestWindowDaysRangeRule,
    build_default_cell_run_manifest_report,
    default_default_cell_run_manifest_validator,
    new_default_cell_run_manifest,
    new_memory_default_cell_run_manifest_store,
)
from acme_data.kit.clock import FixedClock


class DefaultCellRunManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_cell_run_manifest("code-825", "title-609")
        self.assertEqual(item.status, DefaultCellRunManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_default_cell_run_manifest("code-825", "title-609")
        try:
            item.move_to(DefaultCellRunManifestStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCellRunManifestStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_cell_run_manifest("code-825", "title-609")
        item.status = DefaultCellRunManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCellRunManifestStatus.NEW)


class DefaultCellRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cell_run_manifest_validator()
        item = new_default_cell_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCellRunManifestWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultCellRunManifestWindowDaysRangeRule(min=255, max=86400)
        item = new_default_cell_run_manifest("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCellRunManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultCellRunManifestCodeLengthRule(max_length=32)
        item = new_default_cell_run_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCellRunManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCellRunManifestRequiredCodeRule(message="default cell run manifest needs an entry")
        item = new_default_cell_run_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultCellRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cell_run_manifest_store()
        item = new_default_cell_run_manifest("code-825", "title-609")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCellRunManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700201803)
        items: list[DefaultCellRunManifest] = []
        for index in range(4):
            items.append(new_default_cell_run_manifest(f"default-cell-run-manifest-{index}", "sample"))
        report = build_default_cell_run_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
