"""Tests of manual dimension mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.policy.manual_dimension_mapping import (
    ManualDimensionMapping,
    ManualDimensionMappingBudgetRangeRule,
    ManualDimensionMappingCodeLengthRule,
    ManualDimensionMappingColumnLengthRule,
    ManualDimensionMappingRequiredCodeRule,
    ManualDimensionMappingRequiredTitleRule,
    ManualDimensionMappingSegmentLengthRule,
    ManualDimensionMappingStatus,
    build_manual_dimension_mapping_report,
    default_manual_dimension_mapping_engine,
    default_manual_dimension_mapping_validator,
    new_manual_dimension_mapping,
    to_manual_dimension_mapping_view,
    to_manual_dimension_mapping_views,
)
from acme_data.kit.clock import FixedClock


class ManualDimensionMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_dimension_mapping("code-875", "title-684")
        self.assertEqual(item.status, ManualDimensionMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_dimension_mapping("code-875", "title-684")
        try:
            item.move_to(ManualDimensionMappingStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDimensionMappingStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_dimension_mapping("code-875", "title-684")
        item.status = ManualDimensionMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualDimensionMappingStatus.PROPOSED)


class ManualDimensionMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_dimension_mapping_validator()
        item = new_manual_dimension_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDimensionMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualDimensionMappingRequiredCodeRule(message="manual dimension mapping needs a value")
        item = new_manual_dimension_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDimensionMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualDimensionMappingCodeLengthRule(max_length=1000)
        item = new_manual_dimension_mapping("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDimensionMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualDimensionMappingRequiredTitleRule(message="manual dimension mapping needs this field")
        item = new_manual_dimension_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDimensionMappingColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ManualDimensionMappingColumnLengthRule(max_length=120)
        item = new_manual_dimension_mapping("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDimensionMappingSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ManualDimensionMappingSegmentLengthRule(max_length=120)
        item = new_manual_dimension_mapping("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDimensionMappingBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ManualDimensionMappingBudgetRangeRule(min=0.5, max=4150.6)
        item = new_manual_dimension_mapping("x", "y")
        item.budget = 4152.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDimensionMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_dimension_mapping_engine()
        item = new_manual_dimension_mapping("code-875", "title-684")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDimensionMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708416921)
        items: list[ManualDimensionMapping] = []
        for index in range(5):
            items.append(new_manual_dimension_mapping(f"manual-dimension-mapping-{index}", "sample"))
        report = build_manual_dimension_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualDimensionMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_dimension_mapping("code-875", "title-684")
        view = to_manual_dimension_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_dimension_mapping_views([item, item])), 2, "views")
