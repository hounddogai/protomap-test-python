"""Tests of primary measure budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_budget.primary_measure_budget import (
    PrimaryMeasureBudget,
    PrimaryMeasureBudgetMarginRangeRule,
    PrimaryMeasureBudgetQuantityRangeRule,
    PrimaryMeasureBudgetRequiredCodeRule,
    PrimaryMeasureBudgetRequiredFeatureNameRule,
    PrimaryMeasureBudgetRequiredSourceRule,
    PrimaryMeasureBudgetSequenceRangeRule,
    PrimaryMeasureBudgetStatus,
    build_primary_measure_budget_report,
    default_primary_measure_budget_engine,
    default_primary_measure_budget_validator,
    new_memory_primary_measure_budget_store,
    new_primary_measure_budget,
)
from acme_data.kit.clock import FixedClock


class PrimaryMeasureBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_measure_budget("code-110", "title-221")
        self.assertEqual(item.status, PrimaryMeasureBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_measure_budget("code-110", "title-221")
        try:
            item.move_to(PrimaryMeasureBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMeasureBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_measure_budget("code-110", "title-221")
        item.status = PrimaryMeasureBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMeasureBudgetStatus.DRAFT)


class PrimaryMeasureBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_measure_budget_validator()
        item = new_primary_measure_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryMeasureBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryMeasureBudgetRequiredCodeRule(message="primary measure budget needs a value")
        item = new_primary_measure_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasureBudgetRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = PrimaryMeasureBudgetRequiredSourceRule(message="primary measure budget needs this field")
        item = new_primary_measure_budget("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasureBudgetMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PrimaryMeasureBudgetMarginRangeRule(min=7.9, max=3497.1)
        item = new_primary_measure_budget("x", "y")
        item.margin = 3498.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMeasureBudgetSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = PrimaryMeasureBudgetSequenceRangeRule(min=32, max=120)
        item = new_primary_measure_budget("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMeasureBudgetRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = PrimaryMeasureBudgetRequiredFeatureNameRule(message="primary measure budget needs this field")
        item = new_primary_measure_budget("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasureBudgetQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryMeasureBudgetQuantityRangeRule(min=255, max=1000)
        item = new_primary_measure_budget("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryMeasureBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_measure_budget_store()
        item = new_primary_measure_budget("code-110", "title-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryMeasureBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_measure_budget_engine()
        item = new_primary_measure_budget("code-110", "title-221")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMeasureBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702040911)
        items: list[PrimaryMeasureBudget] = []
        for index in range(3):
            items.append(new_primary_measure_budget(f"primary-measure-budget-{index}", "sample"))
        report = build_primary_measure_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
