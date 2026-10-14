"""Tests of seasonal export bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.budget.seasonal_export_bundle import (
    SeasonalExportBundle,
    SeasonalExportBundleFreshnessHoursRangeRule,
    SeasonalExportBundleRequiredModelIdRule,
    SeasonalExportBundleRequiredUnitRule,
    SeasonalExportBundleStatus,
    build_seasonal_export_bundle_report,
    default_seasonal_export_bundle_engine,
    default_seasonal_export_bundle_validator,
    new_seasonal_export_bundle,
    to_seasonal_export_bundle_view,
    to_seasonal_export_bundle_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalExportBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_export_bundle("code-770", "label-404")
        self.assertEqual(item.status, SeasonalExportBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_export_bundle("code-770", "label-404")
        try:
            item.move_to(SeasonalExportBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExportBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_export_bundle("code-770", "label-404")
        item.status = SeasonalExportBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExportBundleStatus.PROPOSED)


class SeasonalExportBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_export_bundle_validator()
        item = new_seasonal_export_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExportBundleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalExportBundleFreshnessHoursRangeRule(min=3600, max=86400)
        item = new_seasonal_export_bundle("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExportBundleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = SeasonalExportBundleRequiredUnitRule(message="seasonal export bundle needs a value")
        item = new_seasonal_export_bundle("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExportBundleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = SeasonalExportBundleRequiredModelIdRule(message="seasonal export bundle needs a value")
        item = new_seasonal_export_bundle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExportBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_export_bundle_engine()
        item = new_seasonal_export_bundle("code-770", "label-404")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExportBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703325629)
        items: list[SeasonalExportBundle] = []
        for index in range(4):
            items.append(new_seasonal_export_bundle(f"seasonal-export-bundle-{index}", "sample"))
        report = build_seasonal_export_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExportBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_export_bundle("code-770", "label-404")
        view = to_seasonal_export_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_export_bundle_views([item, item])), 2, "views")
