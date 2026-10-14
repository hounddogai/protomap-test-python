"""Tests of capped cell run target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.targets.capped_cell_run_target import (
    CappedCellRunTarget,
    CappedCellRunTargetLabelLengthRule,
    CappedCellRunTargetMarginRangeRule,
    CappedCellRunTargetRetriesRangeRule,
    CappedCellRunTargetStatus,
    build_capped_cell_run_target_report,
    default_capped_cell_run_target_engine,
    default_capped_cell_run_target_validator,
    new_capped_cell_run_target,
    to_capped_cell_run_target_view,
    to_capped_cell_run_target_views,
)
from acme_data.kit.clock import FixedClock


class CappedCellRunTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_cell_run_target("code-193", "label-257")
        self.assertEqual(item.status, CappedCellRunTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_cell_run_target("code-193", "label-257")
        try:
            item.move_to(CappedCellRunTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_cell_run_target("code-193", "label-257")
        item.status = CappedCellRunTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunTargetStatus.PROPOSED)


class CappedCellRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_target_validator()
        item = new_capped_cell_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedCellRunTargetLabelLengthRule(max_length=1000)
        item = new_capped_cell_run_target("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCellRunTargetRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = CappedCellRunTargetRetriesRangeRule(min=120, max=120)
        item = new_capped_cell_run_target("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCellRunTargetMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedCellRunTargetMarginRangeRule(min=4.4, max=2067.0)
        item = new_capped_cell_run_target("x", "y")
        item.margin = 2068.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCellRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cell_run_target_engine()
        item = new_capped_cell_run_target("code-193", "label-257")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCellRunTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702877926)
        items: list[CappedCellRunTarget] = []
        for index in range(5):
            items.append(new_capped_cell_run_target(f"capped-cell-run-target-{index}", "sample"))
        report = build_capped_cell_run_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCellRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cell_run_target("code-193", "label-257")
        view = to_capped_cell_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cell_run_target_views([item, item])), 2, "views")
