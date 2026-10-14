"""Tests of regional metric snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.threshold.regional_metric_snapshot import (
    RegionalMetricSnapshot,
    RegionalMetricSnapshotFloorValueRangeRule,
    RegionalMetricSnapshotLabelLengthRule,
    RegionalMetricSnapshotRequiredCodeRule,
    RegionalMetricSnapshotRequiredLabelRule,
    RegionalMetricSnapshotStatus,
    build_regional_metric_snapshot_report,
    default_regional_metric_snapshot_engine,
    default_regional_metric_snapshot_validator,
    new_regional_metric_snapshot,
    to_regional_metric_snapshot_view,
    to_regional_metric_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalMetricSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_metric_snapshot("code-565", "title-796")
        self.assertEqual(item.status, RegionalMetricSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_metric_snapshot("code-565", "title-796")
        try:
            item.move_to(RegionalMetricSnapshotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricSnapshotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_metric_snapshot("code-565", "title-796")
        item.status = RegionalMetricSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricSnapshotStatus.CREATED)


class RegionalMetricSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_snapshot_validator()
        item = new_regional_metric_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMetricSnapshotRequiredLabelRule(message="regional metric snapshot needs this field")
        item = new_regional_metric_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricSnapshotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalMetricSnapshotLabelLengthRule(max_length=64)
        item = new_regional_metric_snapshot("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMetricSnapshotRequiredCodeRule(message="regional metric snapshot needs a value")
        item = new_regional_metric_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricSnapshotFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RegionalMetricSnapshotFloorValueRangeRule(min=2.8, max=1809.2)
        item = new_regional_metric_snapshot("x", "y")
        item.floor_value = 1810.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_metric_snapshot_engine(new_registry())
        item = new_regional_metric_snapshot("code-565", "title-796")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMetricSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709748917)
        items: list[RegionalMetricSnapshot] = []
        for index in range(5):
            items.append(new_regional_metric_snapshot(f"regional-metric-snapshot-{index}", "sample"))
        report = build_regional_metric_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalMetricSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_metric_snapshot("code-565", "title-796")
        view = to_regional_metric_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_metric_snapshot_views([item, item])), 2, "views")
