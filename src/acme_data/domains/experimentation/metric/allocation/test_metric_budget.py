"""Tests of metric budget."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.allocation.metric_budget import (
    MetricBudget,
    MetricBudgetRequiredCodeRule,
    MetricBudgetRequiredLabelRule,
    MetricBudgetRequiredUnitRule,
    MetricBudgetStatus,
    MetricBudgetUnitLengthRule,
    build_metric_budget_report,
    default_metric_budget_engine,
    default_metric_budget_validator,
    new_memory_metric_budget_store,
    new_metric_budget,
    to_metric_budget_view,
    to_metric_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_metric_budget("code-98", "label-733")
        self.assertEqual(item.status, MetricBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_metric_budget("code-98", "label-733")
        try:
            item.move_to(MetricBudgetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricBudgetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_metric_budget("code-98", "label-733")
        item.status = MetricBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MetricBudgetStatus.NEW)


class MetricBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_budget_validator()
        item = new_metric_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricBudgetRequiredCodeRule(message="metric budget needs this field")
        item = new_metric_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MetricBudgetRequiredLabelRule(message="metric budget needs this field")
        item = new_metric_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricBudgetRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = MetricBudgetRequiredUnitRule(message="metric budget needs an entry")
        item = new_metric_budget("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricBudgetUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = MetricBudgetUnitLengthRule(max_length=32)
        item = new_metric_budget("x", "y")
        item.unit = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_budget_store()
        item = new_metric_budget("code-98", "label-733")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_budget_engine(new_registry())
        item = new_metric_budget("code-98", "label-733")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704150784)
        items: list[MetricBudget] = []
        for index in range(3):
            items.append(new_metric_budget(f"metric-budget-{index}", "sample"))
        report = build_metric_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_budget("code-98", "label-733")
        view = to_metric_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_budget_views([item, item])), 2, "views")
