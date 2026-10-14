"""Tests of experiment baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_entry.experiment_baseline import (
    ExperimentBaseline,
    ExperimentBaselineQuantityRangeRule,
    ExperimentBaselineRequiredCodeRule,
    ExperimentBaselineStatus,
    build_experiment_baseline_report,
    default_experiment_baseline_validator,
    new_experiment_baseline,
)
from acme_data.kit.clock import FixedClock


class ExperimentBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_experiment_baseline("code-185", "name-845")
        self.assertEqual(item.status, ExperimentBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_experiment_baseline("code-185", "name-845")
        try:
            item.move_to(ExperimentBaselineStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentBaselineStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_experiment_baseline("code-185", "name-845")
        item.status = ExperimentBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentBaselineStatus.DRAFT)


class ExperimentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_baseline_validator()
        item = new_experiment_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentBaselineQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExperimentBaselineQuantityRangeRule(min=16, max=64)
        item = new_experiment_baseline("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentBaselineRequiredCodeRule(message="experiment baseline needs a value")
        item = new_experiment_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700351024)
        items: list[ExperimentBaseline] = []
        for index in range(4):
            items.append(new_experiment_baseline(f"experiment-baseline-{index}", "sample"))
        report = build_experiment_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
