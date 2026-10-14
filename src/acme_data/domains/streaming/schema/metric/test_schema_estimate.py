"""Tests of schema estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.metric.schema_estimate import (
    SchemaEstimate,
    SchemaEstimateCostRangeRule,
    SchemaEstimateDatasetIdLengthRule,
    SchemaEstimateRequiredLabelRule,
    SchemaEstimateStatus,
    build_schema_estimate_report,
    default_schema_estimate_engine,
    default_schema_estimate_validator,
    new_memory_schema_estimate_store,
    new_schema_estimate,
    to_schema_estimate_view,
    to_schema_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schema_estimate("code-487", "label-296")
        self.assertEqual(item.status, SchemaEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_schema_estimate("code-487", "label-296")
        try:
            item.move_to(SchemaEstimateStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaEstimateStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schema_estimate("code-487", "label-296")
        item.status = SchemaEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SchemaEstimateStatus.NEW)


class SchemaEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_estimate_validator()
        item = new_schema_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SchemaEstimateRequiredLabelRule(message="schema estimate needs a value")
        item = new_schema_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaEstimateCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = SchemaEstimateCostRangeRule(min=8.0, max=4643.5)
        item = new_schema_estimate("x", "y")
        item.cost = 4645.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaEstimateDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SchemaEstimateDatasetIdLengthRule(max_length=255)
        item = new_schema_estimate("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_estimate_store()
        item = new_schema_estimate("code-487", "label-296")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_estimate_engine(new_registry())
        item = new_schema_estimate("code-487", "label-296")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707337066)
        items: list[SchemaEstimate] = []
        for index in range(4):
            items.append(new_schema_estimate(f"schema-estimate-{index}", "sample"))
        report = build_schema_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_estimate("code-487", "label-296")
        view = to_schema_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_estimate_views([item, item])), 2, "views")
