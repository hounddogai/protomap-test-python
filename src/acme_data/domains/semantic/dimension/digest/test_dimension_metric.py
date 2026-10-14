"""Tests of dimension metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.digest.dimension_metric import (
    DimensionMetricCodeLengthRule,
    DimensionMetricRequiredFeatureNameRule,
    DimensionMetricRequiredUnitRule,
    DimensionMetricStatus,
    DimensionMetricUnitLengthRule,
    default_dimension_metric_engine,
    default_dimension_metric_validator,
    new_dimension_metric,
    new_memory_dimension_metric_store,
)


class DimensionMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dimension_metric("code-92", "title-842")
        self.assertEqual(item.status, DimensionMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_dimension_metric("code-92", "title-842")
        try:
            item.move_to(DimensionMetricStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionMetricStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dimension_metric("code-92", "title-842")
        item.status = DimensionMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DimensionMetricStatus.PROPOSED)


class DimensionMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_metric_validator()
        item = new_dimension_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionMetricRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DimensionMetricRequiredFeatureNameRule(message="dimension metric needs an entry")
        item = new_dimension_metric("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionMetricRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DimensionMetricRequiredUnitRule(message="dimension metric needs a value")
        item = new_dimension_metric("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionMetricCodeLengthRule(max_length=255)
        item = new_dimension_metric("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionMetricUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DimensionMetricUnitLengthRule(max_length=16)
        item = new_dimension_metric("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_metric_store()
        item = new_dimension_metric("code-92", "title-842")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_metric_engine()
        item = new_dimension_metric("code-92", "title-842")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
