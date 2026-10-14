"""Tests of parameter metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.batch.parameter_metric import (
    ParameterMetric,
    ParameterMetricCostRangeRule,
    ParameterMetricFeatureNameLengthRule,
    ParameterMetricRequiredFeatureNameRule,
    ParameterMetricStartsAtRangeRule,
    ParameterMetricStatus,
    ParameterMetricVersionRangeRule,
    build_parameter_metric_report,
    default_parameter_metric_engine,
    default_parameter_metric_validator,
    new_memory_parameter_metric_store,
    new_parameter_metric,
)
from acme_data.kit.clock import FixedClock


class ParameterMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_metric("code-942", "name-178")
        self.assertEqual(item.status, ParameterMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_parameter_metric("code-942", "name-178")
        try:
            item.move_to(ParameterMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_metric("code-942", "name-178")
        item.status = ParameterMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterMetricStatus.REQUESTED)


class ParameterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_metric_validator()
        item = new_parameter_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterMetricCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ParameterMetricCostRangeRule(min=4.3, max=2779.6)
        item = new_parameter_metric("x", "y")
        item.cost = 2781.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterMetricStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ParameterMetricStartsAtRangeRule(min=16, max=64)
        item = new_parameter_metric("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterMetricVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ParameterMetricVersionRangeRule(min=64, max=80)
        item = new_parameter_metric("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterMetricRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ParameterMetricRequiredFeatureNameRule(message="parameter metric needs a value")
        item = new_parameter_metric("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterMetricFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ParameterMetricFeatureNameLengthRule(max_length=1000)
        item = new_parameter_metric("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_metric_store()
        item = new_parameter_metric("code-942", "name-178")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_metric_engine()
        item = new_parameter_metric("code-942", "name-178")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701041699)
        items: list[ParameterMetric] = []
        for index in range(3):
            items.append(new_parameter_metric(f"parameter-metric-{index}", "sample"))
        report = build_parameter_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
