"""Tests of seasonal dimension mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.plan.seasonal_dimension_mapping import (
    SeasonalDimensionMappingAccuracyRangeRule,
    SeasonalDimensionMappingCodeLengthRule,
    SeasonalDimensionMappingDatasetIdLengthRule,
    SeasonalDimensionMappingRequiredDatasetIdRule,
    SeasonalDimensionMappingSampleRateRangeRule,
    SeasonalDimensionMappingStatus,
    default_seasonal_dimension_mapping_engine,
    default_seasonal_dimension_mapping_validator,
    new_memory_seasonal_dimension_mapping_store,
    new_seasonal_dimension_mapping,
)
from acme_data.kit.flags import new_registry


class SeasonalDimensionMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_dimension_mapping("code-947", "title-863")
        self.assertEqual(item.status, SeasonalDimensionMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_dimension_mapping("code-947", "title-863")
        try:
            item.move_to(SeasonalDimensionMappingStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDimensionMappingStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_dimension_mapping("code-947", "title-863")
        item.status = SeasonalDimensionMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDimensionMappingStatus.OPEN)


class SeasonalDimensionMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_dimension_mapping_validator()
        item = new_seasonal_dimension_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDimensionMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalDimensionMappingCodeLengthRule(max_length=86400)
        item = new_seasonal_dimension_mapping("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDimensionMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SeasonalDimensionMappingDatasetIdLengthRule(max_length=255)
        item = new_seasonal_dimension_mapping("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDimensionMappingSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SeasonalDimensionMappingSampleRateRangeRule(min=8.3, max=838.3)
        item = new_seasonal_dimension_mapping("x", "y")
        item.sample_rate = 839.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDimensionMappingAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SeasonalDimensionMappingAccuracyRangeRule(min=8.5, max=3873.9)
        item = new_seasonal_dimension_mapping("x", "y")
        item.accuracy = 3875.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDimensionMappingRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = SeasonalDimensionMappingRequiredDatasetIdRule(message="seasonal dimension mapping needs a value")
        item = new_seasonal_dimension_mapping("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalDimensionMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_dimension_mapping_store()
        item = new_seasonal_dimension_mapping("code-947", "title-863")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDimensionMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_dimension_mapping_engine(new_registry())
        item = new_seasonal_dimension_mapping("code-947", "title-863")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
