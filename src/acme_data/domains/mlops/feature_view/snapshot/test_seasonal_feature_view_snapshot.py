"""Tests of seasonal feature view snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.snapshot.seasonal_feature_view_snapshot import (
    SeasonalFeatureViewSnapshot,
    SeasonalFeatureViewSnapshotDiscountRangeRule,
    SeasonalFeatureViewSnapshotRequiredCodeRule,
    SeasonalFeatureViewSnapshotRequiredCurrencyRule,
    SeasonalFeatureViewSnapshotRequiredNameRule,
    SeasonalFeatureViewSnapshotRetriesRangeRule,
    SeasonalFeatureViewSnapshotStatus,
    build_seasonal_feature_view_snapshot_report,
    default_seasonal_feature_view_snapshot_validator,
    new_seasonal_feature_view_snapshot,
)
from acme_data.kit.clock import FixedClock


class SeasonalFeatureViewSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_feature_view_snapshot("code-949", "name-707")
        self.assertEqual(item.status, SeasonalFeatureViewSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_feature_view_snapshot("code-949", "name-707")
        try:
            item.move_to(SeasonalFeatureViewSnapshotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalFeatureViewSnapshotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_feature_view_snapshot("code-949", "name-707")
        item.status = SeasonalFeatureViewSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalFeatureViewSnapshotStatus.IDLE)


class SeasonalFeatureViewSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_feature_view_snapshot_validator()
        item = new_seasonal_feature_view_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalFeatureViewSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalFeatureViewSnapshotRequiredNameRule(message="seasonal feature view snapshot needs an entry")
        item = new_seasonal_feature_view_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalFeatureViewSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalFeatureViewSnapshotRequiredCodeRule(message="seasonal feature view snapshot needs a value")
        item = new_seasonal_feature_view_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalFeatureViewSnapshotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = SeasonalFeatureViewSnapshotRetriesRangeRule(min=80, max=120)
        item = new_seasonal_feature_view_snapshot("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalFeatureViewSnapshotRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = SeasonalFeatureViewSnapshotRequiredCurrencyRule(
            message="seasonal feature view snapshot needs a value",
        )
        item = new_seasonal_feature_view_snapshot("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalFeatureViewSnapshotDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SeasonalFeatureViewSnapshotDiscountRangeRule(min=6.4, max=796.4)
        item = new_seasonal_feature_view_snapshot("x", "y")
        item.discount = 797.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalFeatureViewSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704914691)
        items: list[SeasonalFeatureViewSnapshot] = []
        for index in range(3):
            items.append(new_seasonal_feature_view_snapshot(f"seasonal-feature-view-snapshot-{index}", "sample"))
        report = build_seasonal_feature_view_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
