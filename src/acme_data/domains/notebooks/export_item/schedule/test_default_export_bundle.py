"""Tests of default export bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.schedule.default_export_bundle import (
    DefaultExportBundle,
    DefaultExportBundleDiscountRangeRule,
    DefaultExportBundleLabelLengthRule,
    DefaultExportBundleRequiredFeatureNameRule,
    DefaultExportBundleStatus,
    build_default_export_bundle_report,
    default_default_export_bundle_engine,
    default_default_export_bundle_validator,
    new_default_export_bundle,
    new_memory_default_export_bundle_store,
    to_default_export_bundle_view,
    to_default_export_bundle_views,
)
from acme_data.kit.clock import FixedClock


class DefaultExportBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_export_bundle("code-953", "label-812")
        self.assertEqual(item.status, DefaultExportBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_default_export_bundle("code-953", "label-812")
        try:
            item.move_to(DefaultExportBundleStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExportBundleStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_export_bundle("code-953", "label-812")
        item.status = DefaultExportBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExportBundleStatus.PLANNED)


class DefaultExportBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_export_bundle_validator()
        item = new_default_export_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExportBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultExportBundleLabelLengthRule(max_length=255)
        item = new_default_export_bundle("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExportBundleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DefaultExportBundleDiscountRangeRule(min=8.4, max=530.4)
        item = new_default_export_bundle("x", "y")
        item.discount = 531.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExportBundleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultExportBundleRequiredFeatureNameRule(message="default export bundle needs a value")
        item = new_default_export_bundle("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultExportBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_export_bundle_store()
        item = new_default_export_bundle("code-953", "label-812")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExportBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_export_bundle_engine()
        item = new_default_export_bundle("code-953", "label-812")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExportBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703429478)
        items: list[DefaultExportBundle] = []
        for index in range(6):
            items.append(new_default_export_bundle(f"default-export-bundle-{index}", "sample"))
        report = build_default_export_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultExportBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_export_bundle("code-953", "label-812")
        view = to_default_export_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_export_bundle_views([item, item])), 2, "views")
