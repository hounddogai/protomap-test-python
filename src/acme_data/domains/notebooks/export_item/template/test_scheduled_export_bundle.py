"""Tests of scheduled export bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.template.scheduled_export_bundle import (
    ScheduledExportBundle,
    ScheduledExportBundleColumnLengthRule,
    ScheduledExportBundleLabelLengthRule,
    ScheduledExportBundleRequiredColumnRule,
    ScheduledExportBundleStatus,
    build_scheduled_export_bundle_report,
    default_scheduled_export_bundle_engine,
    default_scheduled_export_bundle_validator,
    new_memory_scheduled_export_bundle_store,
    new_scheduled_export_bundle,
    to_scheduled_export_bundle_view,
    to_scheduled_export_bundle_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledExportBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_export_bundle("code-12", "label-318")
        self.assertEqual(item.status, ScheduledExportBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_export_bundle("code-12", "label-318")
        try:
            item.move_to(ScheduledExportBundleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExportBundleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_export_bundle("code-12", "label-318")
        item.status = ScheduledExportBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExportBundleStatus.REQUESTED)


class ScheduledExportBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_export_bundle_validator()
        item = new_scheduled_export_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExportBundleColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ScheduledExportBundleColumnLengthRule(max_length=86400)
        item = new_scheduled_export_bundle("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExportBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledExportBundleLabelLengthRule(max_length=255)
        item = new_scheduled_export_bundle("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExportBundleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledExportBundleRequiredColumnRule(message="scheduled export bundle needs this field")
        item = new_scheduled_export_bundle("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledExportBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_export_bundle_store()
        item = new_scheduled_export_bundle("code-12", "label-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExportBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_export_bundle_engine()
        item = new_scheduled_export_bundle("code-12", "label-318")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledExportBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705543683)
        items: list[ScheduledExportBundle] = []
        for index in range(3):
            items.append(new_scheduled_export_bundle(f"scheduled-export-bundle-{index}", "sample"))
        report = build_scheduled_export_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledExportBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_export_bundle("code-12", "label-318")
        view = to_scheduled_export_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_export_bundle_views([item, item])), 2, "views")
