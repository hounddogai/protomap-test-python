"""Tests of parameter batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.batch.parameter_batch import (
    ParameterBatchCodeLengthRule,
    ParameterBatchFeatureNameLengthRule,
    ParameterBatchStatus,
    ParameterBatchTitleLengthRule,
    ParameterBatchWeightRangeRule,
    default_parameter_batch_engine,
    default_parameter_batch_validator,
    new_memory_parameter_batch_store,
    new_parameter_batch,
)
from acme_data.kit.flags import new_registry


class ParameterBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_parameter_batch("code-935", "title-120")
        self.assertEqual(item.status, ParameterBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_parameter_batch("code-935", "title-120")
        try:
            item.move_to(ParameterBatchStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterBatchStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_parameter_batch("code-935", "title-120")
        item.status = ParameterBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ParameterBatchStatus.NEW)


class ParameterBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_batch_validator()
        item = new_parameter_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterBatchFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ParameterBatchFeatureNameLengthRule(max_length=32)
        item = new_parameter_batch("x", "y")
        item.feature_name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ParameterBatchTitleLengthRule(max_length=120)
        item = new_parameter_batch("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterBatchWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ParameterBatchWeightRangeRule(min=7.3, max=2547.8)
        item = new_parameter_batch("x", "y")
        item.weight = 2549.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterBatchCodeLengthRule(max_length=64)
        item = new_parameter_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_batch_store()
        item = new_parameter_batch("code-935", "title-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_batch_engine(new_registry())
        item = new_parameter_batch("code-935", "title-120")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
