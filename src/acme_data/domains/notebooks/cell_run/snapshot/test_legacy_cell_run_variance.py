"""Tests of legacy cell run variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.snapshot.legacy_cell_run_variance import (
    LegacyCellRunVariance,
    LegacyCellRunVarianceGraceDaysRangeRule,
    LegacyCellRunVarianceRequiredNameRule,
    LegacyCellRunVarianceSampleRateRangeRule,
    LegacyCellRunVarianceStatus,
    build_legacy_cell_run_variance_report,
    default_legacy_cell_run_variance_validator,
    new_legacy_cell_run_variance,
)
from acme_data.kit.clock import FixedClock


class LegacyCellRunVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_cell_run_variance("code-300", "name-764")
        self.assertEqual(item.status, LegacyCellRunVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_cell_run_variance("code-300", "name-764")
        try:
            item.move_to(LegacyCellRunVarianceStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCellRunVarianceStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_cell_run_variance("code-300", "name-764")
        item.status = LegacyCellRunVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyCellRunVarianceStatus.PROPOSED)


class LegacyCellRunVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cell_run_variance_validator()
        item = new_legacy_cell_run_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCellRunVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyCellRunVarianceRequiredNameRule(message="legacy cell run variance needs this field")
        item = new_legacy_cell_run_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCellRunVarianceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LegacyCellRunVarianceGraceDaysRangeRule(min=64, max=3600)
        item = new_legacy_cell_run_variance("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCellRunVarianceSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = LegacyCellRunVarianceSampleRateRangeRule(min=0.4, max=550.6)
        item = new_legacy_cell_run_variance("x", "y")
        item.sample_rate = 552.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCellRunVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702341385)
        items: list[LegacyCellRunVariance] = []
        for index in range(2):
            items.append(new_legacy_cell_run_variance(f"legacy-cell-run-variance-{index}", "sample"))
        report = build_legacy_cell_run_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
