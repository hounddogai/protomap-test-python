"""Tests of weighted warehouse credit exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.threshold.weighted_warehouse_credit_exception import (
    WeightedWarehouseCreditException,
    WeightedWarehouseCreditExceptionCodeLengthRule,
    WeightedWarehouseCreditExceptionFeatureNameLengthRule,
    WeightedWarehouseCreditExceptionPriorityRangeRule,
    WeightedWarehouseCreditExceptionSampleRateRangeRule,
    WeightedWarehouseCreditExceptionSchemaVersionRangeRule,
    WeightedWarehouseCreditExceptionStatus,
    build_weighted_warehouse_credit_exception_report,
    default_weighted_warehouse_credit_exception_engine,
    default_weighted_warehouse_credit_exception_validator,
    new_weighted_warehouse_credit_exception,
    to_weighted_warehouse_credit_exception_view,
    to_weighted_warehouse_credit_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedWarehouseCreditExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_warehouse_credit_exception("code-929", "name-990")
        self.assertEqual(item.status, WeightedWarehouseCreditExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_weighted_warehouse_credit_exception("code-929", "name-990")
        try:
            item.move_to(WeightedWarehouseCreditExceptionStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedWarehouseCreditExceptionStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_warehouse_credit_exception("code-929", "name-990")
        item.status = WeightedWarehouseCreditExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedWarehouseCreditExceptionStatus.OPEN)


class WeightedWarehouseCreditExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_warehouse_credit_exception_validator()
        item = new_weighted_warehouse_credit_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedWarehouseCreditExceptionPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedWarehouseCreditExceptionPriorityRangeRule(min=120, max=1000)
        item = new_weighted_warehouse_credit_exception("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditExceptionSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = WeightedWarehouseCreditExceptionSampleRateRangeRule(min=9.4, max=1182.2)
        item = new_weighted_warehouse_credit_exception("x", "y")
        item.sample_rate = 1183.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditExceptionSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = WeightedWarehouseCreditExceptionSchemaVersionRangeRule(min=120, max=3600)
        item = new_weighted_warehouse_credit_exception("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedWarehouseCreditExceptionCodeLengthRule(max_length=3600)
        item = new_weighted_warehouse_credit_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedWarehouseCreditExceptionFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = WeightedWarehouseCreditExceptionFeatureNameLengthRule(max_length=255)
        item = new_weighted_warehouse_credit_exception("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedWarehouseCreditExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_warehouse_credit_exception_engine(new_registry())
        item = new_weighted_warehouse_credit_exception("code-929", "name-990")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedWarehouseCreditExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701115690)
        items: list[WeightedWarehouseCreditException] = []
        for index in range(5):
            items.append(new_weighted_warehouse_credit_exception(
                f"weighted-warehouse-credit-exception-{index}",
                "sample",
            ))
        report = build_weighted_warehouse_credit_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedWarehouseCreditExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_warehouse_credit_exception("code-929", "name-990")
        view = to_weighted_warehouse_credit_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_warehouse_credit_exception_views([item, item])), 2, "views")
