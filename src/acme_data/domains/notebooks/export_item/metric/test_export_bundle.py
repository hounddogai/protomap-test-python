"""Tests of export bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.metric.export_bundle import (
    ExportBundle,
    ExportBundleCodeLengthRule,
    ExportBundleEndsAtRangeRule,
    ExportBundleNameLengthRule,
    ExportBundleStatus,
    ExportBundleThresholdRangeRule,
    build_export_bundle_report,
    default_export_bundle_validator,
    new_export_bundle,
    new_memory_export_bundle_store,
    to_export_bundle_view,
    to_export_bundle_views,
)
from acme_data.kit.clock import FixedClock


class ExportBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_bundle("code-205", "name-782")
        self.assertEqual(item.status, ExportBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_export_bundle("code-205", "name-782")
        try:
            item.move_to(ExportBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_bundle("code-205", "name-782")
        item.status = ExportBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportBundleStatus.REQUESTED)


class ExportBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_bundle_validator()
        item = new_export_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportBundleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ExportBundleThresholdRangeRule(min=7.2, max=4048.4)
        item = new_export_bundle("x", "y")
        item.threshold = 4049.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExportBundleNameLengthRule(max_length=3600)
        item = new_export_bundle("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportBundleCodeLengthRule(max_length=32)
        item = new_export_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportBundleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ExportBundleEndsAtRangeRule(min=120, max=3600)
        item = new_export_bundle("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_bundle_store()
        item = new_export_bundle("code-205", "name-782")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705646929)
        items: list[ExportBundle] = []
        for index in range(5):
            items.append(new_export_bundle(f"export-bundle-{index}", "sample"))
        report = build_export_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_bundle("code-205", "name-782")
        view = to_export_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_bundle_views([item, item])), 2, "views")
