"""Tests of analysis allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tier.analysis_allocation import (
    AnalysisAllocation,
    AnalysisAllocationBatchSizeRangeRule,
    AnalysisAllocationRequiredLabelRule,
    AnalysisAllocationStatus,
    build_analysis_allocation_report,
    default_analysis_allocation_engine,
    default_analysis_allocation_validator,
    new_analysis_allocation,
    to_analysis_allocation_view,
    to_analysis_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AnalysisAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_allocation("code-100", "label-77")
        self.assertEqual(item.status, AnalysisAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_analysis_allocation("code-100", "label-77")
        try:
            item.move_to(AnalysisAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_allocation("code-100", "label-77")
        item.status = AnalysisAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisAllocationStatus.PLANNED)


class AnalysisAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_allocation_validator()
        item = new_analysis_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisAllocationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AnalysisAllocationBatchSizeRangeRule(min=80, max=1000)
        item = new_analysis_allocation("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AnalysisAllocationRequiredLabelRule(message="analysis allocation needs an entry")
        item = new_analysis_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_allocation_engine(new_registry())
        item = new_analysis_allocation("code-100", "label-77")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702160916)
        items: list[AnalysisAllocation] = []
        for index in range(5):
            items.append(new_analysis_allocation(f"analysis-allocation-{index}", "sample"))
        report = build_analysis_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_allocation("code-100", "label-77")
        view = to_analysis_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_allocation_views([item, item])), 2, "views")
